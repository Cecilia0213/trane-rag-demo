"""Deterministic proof of concept for the Trane RAG design.

Run: python trane_rag_demo.py
Keep trane_demo_data.json beside this file. No external packages or network.
The fixture supplies structured approvals, mock attachments and prepared
image text. Keyword retrieval and rule-based answers demonstrate the flow.
The 180-case pilot evaluation is specified separately in the design.
"""

import argparse
import json
from datetime import date, datetime, timezone
from hashlib import sha256
from pathlib import Path


class Demo:
    """Run the permission-aware Q&A demo with synthetic accounts and documents."""
    def __init__(self, fixture):
        """Load the fixture and initialize request tracking, conversations, and audit events."""
        self.accounts = {
            name: set(groups) for name, groups in fixture["accounts"].items()
        }
        self.documents = {doc["id"]: doc for doc in fixture["documents"]}
        self.history = {}
        self.audit = []
        self.request_count = 0
        self.conversation_count = 0
        self.policy_revision = 1

    def revoke(self, account, group):
        """Remove an account from a group and advance the demo policy version."""
        self.accounts[account].remove(group)
        self.policy_revision += 1

    def can_read(self, account, doc):
        """Check whether the account can read the document and its parent, if any."""
        if not self.accounts[account].intersection(doc["groups"]):
            return False
        parent = doc.get("parent_id")
        # An attachment is visible only if both it and its parent are readable.
        return parent is None or self.can_read(account, self.documents[parent])

    def retrieve(self, question, account, topic, as_of=None):
        # Apply current permissions and the historical cutoff before ranking or expanding.
        """Return keyword matches and related evidence within current access and any date cutoff."""
        available = [
            doc for doc in self.documents.values()
            if self.can_read(account, doc)
            and (as_of is None or datetime.fromisoformat(doc["time"]).date() <= as_of)
        ]
        if topic:
            seeds = [doc for doc in available if doc["topic"] == topic and doc["terms"]]
        else:
            query = question.casefold()
            ranked = [
                (sum(term.casefold() in query for term in doc["terms"]), doc)
                for doc in available
            ]
            ranked.sort(key=lambda match: match[0], reverse=True)
            seeds = [doc for score, doc in ranked[:1] if score]
        threads = {doc["thread"] for doc in seeds if "thread" in doc}
        related = [doc for doc in available if doc.get("thread") in threads]
        links = {link for doc in seeds for link in doc.get("source_refs", [])}
        linked_sources = [doc for doc in available if doc["id"] in links]
        evidence = {doc["id"]: doc for doc in seeds + related + linked_sources}
        current = [doc for doc in evidence.values() if self.can_read(account, doc)]
        return seeds, sorted(current, key=lambda doc: datetime.fromisoformat(doc["time"]))

    def ask(self, question, account, conversation_id=None, *, as_of=None):
        """Answer a question or follow-up and record the evidence and outcome under one request ID."""
        cutoff = date.fromisoformat(as_of) if as_of else None
        self.request_count += 1
        request_id = f"q-{self.request_count:03d}"
        supplied_id = conversation_id is not None
        if not supplied_id:
            self.conversation_count += 1
            conversation_id = f"c-{self.conversation_count:03d}"
            self.history[conversation_id] = (account, None)
        session = self.history.get(conversation_id)
        access_denied = session is None or session[0] != account
        # Keep the topic, then retrieve evidence again under the account's current access.
        topic = session[1] if session and not access_denied and (
            "接着" in question or "following up" in question.casefold()
        ) else None
        seeds, evidence = (
            ([], []) if access_denied else self.retrieve(question, account, topic, cutoff)
        )
        if seeds:
            self.history[conversation_id] = (account, seeds[0]["topic"])
        self.record(
            request_id, account, conversation_id, "retrieval",
            access_decision="denied" if access_denied else "authorized_scope",
            as_of=cutoff.isoformat() if cutoff else None,
            seed_ids=[doc["id"] for doc in seeds],
            evidence_ids=[doc["id"] for doc in evidence],
            evidence_versions=[source_version(doc) for doc in evidence],
        )
        answer_by_topic = {
            "pricing": answer_pricing,
            "spec_attachment": answer_attachment,
            "alarm_relay": answer_alarm_relay,
        }
        answer_rule = answer_by_topic.get(seeds[0]["topic"]) if seeds else None
        if answer_rule:
            status, answer, cited, reason = answer_rule(question, evidence)
        elif evidence:
            answer = " ".join(doc["text"] for doc in evidence)
            cited = evidence
            reason = "authorized_source"
            status = "answered"
        else:
            answer = "根据可查阅的资料，暂时无法确认。"
            cited = []
            reason = "conversation_access_denied" if access_denied else "no_visible_evidence"
            status = "abstained"
        self.record(
            request_id, account, conversation_id, "answer",
            answer_implementation="rules-v2", status=status,
            reason=reason, cited_ids=[doc["id"] for doc in cited],
            cited_versions=[source_version(doc) for doc in cited],
        )
        return {
            "request_id": request_id, "conversation_id": conversation_id,
            "status": status, "answer": answer,
            "citations": [citation(doc) for doc in cited],
        }

    def record(self, request_id, account, conversation_id, stage, **details):
        """Append an audit event for one stage of a request."""
        self.audit.append({
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "request_id": request_id, "staff_alias": account,
            "conversation_id": conversation_id, "stage": stage,
            "policy_version": f"synthetic-v{self.policy_revision}", **details,
        })


def citation(doc):
    """Build the citation returned for a source document."""
    return {
        "id": doc["id"], "source_type": doc["type"], "title": doc["title"],
        "source_time": doc["time"], "location": doc["location"],
        "source_version": source_version(doc)["version"], "snippet": doc["text"],
        "path": f"/v1/sources/{doc['id']}",
    }


def source_version(doc):
    """Return the source ID, version, and location for the audit trail."""
    return {
        "id": doc["id"], "version": doc.get("version", "v1"), "location": doc["location"],
    }


def answer_pricing(question, evidence):
    """Resolve the pricing decision from visible proposals, approvals, and revisions."""
    proposals = {doc["id"]: doc for doc in evidence if "proposal" in doc}
    approvals = [doc for doc in evidence if doc.get("approves") in proposals]
    if not approvals:
        if not proposals:
            return "abstained", "根据可查阅的资料，暂时无法确认。", [], "no_visible_proposal"
        proposal = list(proposals.values())[-1]
        terms = proposal["proposal"]
        answer = (
            f"可见提案建议提价 {terms['increase']}，"
            f"{terms['region']}拟于 {terms['effective_date']} 生效。"
            "根据可查阅的资料，无法确认最终批准结果。"
        )
        return "partial", answer, [proposal], "approval_unconfirmed"
    approval = approvals[-1]
    proposed = proposals[approval["approves"]]
    terms = proposed["proposal"]
    if not any(word in question.casefold() for word in ("生效", "哪天", "日期", "when")):
        return "answered", f"已批准产品 X 提价 {terms['increase']}。", [proposed, approval], "approved_proposal"
    revisions = {}
    for doc in evidence:
        revision = doc.get("revision")
        # A group-specific revision leaves the base date in place for other customers.
        if revision and revision["approves"] == approval["id"] and revision["region"] == terms["region"]:
            revisions[revision["customer_group"]] = doc
    if revisions:
        dates = [f"其他{terms['region']}客户 {terms['effective_date']}"]
        for group, doc in revisions.items():
            dates.append(f"{terms['region']}{group} {doc['revision']['effective_date']}")
        return "answered", "；".join(dates) + "。", [proposed, approval, *revisions.values()], "scoped_revision"
    answer = f"可见批准方案中的{terms['region']}生效日期为 {terms['effective_date']}。"
    return "answered", answer, [proposed, approval], "approved_date"


def answer_attachment(_question, evidence):
    """Find the approved specification by matching its attachment ID, parent, and content hash."""
    attachments = {doc["id"]: doc for doc in evidence if "mock_file_payload" in doc}
    approved = {}
    for doc in evidence:
        reference = doc.get("attachment_approval")
        if reference is None:
            continue
        attachment = attachments.get(reference["attachment_id"])
        if attachment is None or reference["parent_id"] != attachment["parent_id"]:
            continue
        # Bind the approval to the mock file content as well as the parent email.
        digest = sha256(attachment["mock_file_payload"].encode("utf-8")).hexdigest()
        if reference["sha256"] == digest:
            approved[attachment["id"]] = (attachment, doc)
    if len(approved) == 1:
        attachment, approval = next(iter(approved.values()))
        answer = f"获准对外使用的压力上限为 {attachment['pressure_limit']}。"
        return "answered", answer, [attachment, approval], "attachment_approval_verified"
    limits = " ".join(doc["text"] for doc in attachments.values())
    return (
        "partial", f"{limits} 根据可查阅的资料，无法确认唯一获批的对外上限。",
        list(attachments.values()), "attachment_approval_unconfirmed",
    )


def answer_alarm_relay(_question, evidence):
    """Identify the relay and confirm its protocol using the linked image and matching manual."""
    sources = {doc["id"]: doc for doc in evidence}
    email = next(doc for doc in evidence if "source_refs" in doc)
    linked = [sources[ref] for ref in email["source_refs"] if ref in sources]
    image = next((doc for doc in linked if doc["type"] == "image"), None)
    manual = next((doc for doc in linked if doc["type"] == "pdf"), None)
    if image is None:
        return "abstained", "根据可查阅的资料，暂时无法确认完整的告警转发链路。", [], "relay_evidence_missing"
    component = image["relay_component"]
    # Use the manual only when it describes the component and version shown in the image.
    if manual and manual["version"] == image["version"] and manual["relay_component"] == component:
        answer = f"{component}负责转发 Product X 告警，使用 {manual['protocol']} 协议。"
        return "answered", answer, [email, image, manual], "relay_sources_matched"
    answer = f"架构图显示{component}负责转发告警。根据可查阅的资料，无法确认对应版本使用的协议。"
    return "partial", answer, [email, image], "relay_protocol_unconfirmed"


def run_checks(demo):
    """Run the synthetic question scenarios and verify the audit trail."""
    def record(label, result, expected, cited, *, status="answered", excluded=()):
        """Check the scenario result and print its status, answer, and citations."""
        assert result["status"] == status, (label, result)
        assert all(value in result["answer"] for value in expected), (label, result)
        assert {doc["id"] for doc in result["citations"]} == set(cited), (label, result)
        assert all(value not in result["answer"] for value in excluded), (label, result)
        refs = ", ".join(
            f"{ref['id']}@{ref['source_version']} ({ref['location']})"
            for ref in result["citations"]
        )
        print(f"PASS | {label} | {status} | {result['answer']} | citations: {refs or 'none'}")

    record("onboarding", demo.ask("入职第一天做什么？", "new_hire"), ("企业账号", "安全培训"), ["D1"])
    record("cross-team lookup", demo.ask("测试环境谁负责，怎么申请？", "new_hire"), ("平台工程", "服务台"), ["D2", "D3"])
    pricing = demo.ask("产品 X 第三季度调价最终决定是什么？", "project")
    record("historical decision", pricing, ("5%",), ["M1", "M2"])
    question = "接着上次的 Product X price increase，华东客户什么时候生效？"
    session = pricing["conversation_id"]
    record(
        "mixed-language follow-up and scoped revision",
        demo.ask(question, "project", session),
        ("其他华东客户 2025-09-15", "华东经销商 2025-09-22"), ["M1", "M2", "M3"],
    )
    historical = demo.ask(
        "截至 2025-09-05，产品 X 调价的获批生效日期是什么？", "project", as_of="2025-09-05",
    )
    record(
        "historical cutoff | 2025-09-05", historical,
        ("华东生效日期为 2025-09-15",), ["M1", "M2"], excluded=("2025-09-22",),
    )
    historical_trace = demo.audit[-2]
    assert historical_trace["as_of"] == "2025-09-05"
    assert historical_trace["evidence_ids"] == ["M1", "M2"]
    record("policy lookup", demo.ask("住宿报销上限是多少？", "new_hire"), ("每间每晚 450 元",), ["D4"])
    record("product materials", demo.ask("哪里能找产品 X 手册？", "new_hire"), ("第 8 页",), ["D5"])
    record("architecture screenshot text fixture", demo.ask("截图有哪些核心组件？", "project"), ("API 网关", "控制服务", "遥测存储"), ["D6"])
    pressure_question = "Product X 的规格书批准对外使用的压力上限是多少？"
    record(
        "same-name attachment | approved v1",
        demo.ask(pressure_question, "project"), ("获准对外使用", "8 bar"), ["P1", "S2"],
        excluded=("10 bar",),
    )
    record(
        "same-name attachment | approval unavailable",
        demo.ask(pressure_question, "sales"), ("8 bar", "10 bar", "无法确认"), ["P1", "P2"],
        status="partial",
    )
    alarm_question = "Product X 哪个组件转发告警，用什么协议？"
    record("cross-source alarm relay", demo.ask(alarm_question, "project"), ("API 网关", "MQTT"), ["D7", "D6", "D8"])
    record(
        "cross-source alarm relay | image restricted",
        demo.ask(alarm_question, "sales"), ("无法确认",), [], status="abstained",
        excluded=("API 网关", "MQTT"),
    )
    record(
        "restricted approval | visible proposal",
        demo.ask("产品 X 调价最终决定是什么？", "sales"), ("5%", "2025-09-15", "无法确认"), ["M1"],
        status="partial", excluded=("2025-09-22",),
    )
    record(
        "restricted screenshot", demo.ask("截图有哪些核心组件？", "new_hire"),
        ("无法确认",), [], status="abstained",
    )
    record(
        "conversation ownership", demo.ask(question, "sales", session),
        ("无法确认",), [], status="abstained",
    )

    demo.revoke("project", "pricing")
    result = demo.ask(question, "project", session)
    record(
        "access revoked after first turn", result, ("2025-09-15", "无法确认"), ["M1"],
        status="partial", excluded=("2025-09-22",),
    )
    trace = [event for event in demo.audit if event["request_id"] == result["request_id"]]
    # One request ID ties together the visible evidence and the final citations after revocation.
    assert trace[0]["stage"] == "retrieval" and trace[0]["evidence_ids"] == ["M1"]
    assert trace[1]["reason"] == "approval_unconfirmed" and trace[1]["cited_ids"] == ["M1"]
    assert trace[0]["evidence_versions"] == trace[1]["cited_versions"]
    assert all(event["policy_version"] == "synthetic-v2" for event in trace)
    assert all("question" not in event and "answer" not in event for event in trace)
    print("PASS | audit joins retrieval and answer by request_id without logging raw content")
    print(json.dumps(trace, ensure_ascii=False, indent=2))
    print(f"\nVerified {demo.request_count} scenario checks and 1 audit check on synthetic data.")


def main():
    """Load the sample data, run the checks, and optionally export the audit trail."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit-out", type=Path, help="Optional path for synthetic JSONL audit events")
    args = parser.parse_args()
    path = Path(__file__).with_name("trane_demo_data.json")
    demo = Demo(json.loads(path.read_text(encoding="utf-8")))
    run_checks(demo)
    if args.audit_out:
        with args.audit_out.open("x", encoding="utf-8") as stream:
            for event in demo.audit:
                stream.write(json.dumps(event, ensure_ascii=False) + "\n")


if __name__ == "__main__":
    main()
