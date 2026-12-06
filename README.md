# Enterprise Knowledge-Base RAG Q&A System

**Python Prototype for the Interview Assignment**

A small Python prototype for answering questions about enterprise documents. It checks what each employee can access, finds related evidence, and returns an answer with citations or explains what it cannot confirm. The included sample run checks **16 scenarios and one audit trace**.

## What the demo shows

| Try reading the result for… | What you should see |
| --- | --- |
| **Two attachments with the same filename** | The approved specification says **8 bar**. The newer draft says 10 bar. The answer cites page 12 of the approved copy and its approval email. |
| **A decision as of 5 September** | The answer uses the 15 September effective date supported by the approval available at the cutoff. The later distributor revision is excluded from that answer. |
| **Follow-up after access is revoked** | The employee can still see the proposal and gets a partial answer. The answer says the approval cannot be confirmed and cites only the visible proposal. |
| **An answer across three sources** | The API gateway uses MQTT to relay alarms in the sample data. The citations point to an email, the referenced screenshot, and page 12 of the matching manual. |
| **Audit trail** | A request ID links the permission decision, retrieved evidence, final status and cited source versions. Raw questions and answers stay out of the audit log. |

The sample run also includes onboarding, cross-team lookup, policy search, product materials and a mixed Chinese–English follow-up.

## Run locally

Put the script and data file in the same folder. The demo uses Python 3.8+ and the standard library. It works offline.

```bash
python trane_rag_demo.py
```

Each result shows its status, answer and citations. To export the audit events, provide a new output filename.

```bash
python trane_rag_demo.py --audit-out audit.jsonl
```

## Demo test results

The local run passed 16 scenario checks and one audit check using synthetic data.

![Python demo test results](./demo-test-results.png)

## How to read the code

- [trane_rag_demo.py](trane_rag_demo.py) contains the retrieval logic, answer rules, citation handling, audit logging and built-in checks.
- [trane_demo_data.json](trane_demo_data.json) contains the simulated accounts, emails and document excerpts.

All data are fictional. The prototype uses keyword matching, rule-based answers and prepared screenshot text. The same-name PDF example uses mock file contents to demonstrate hash-based approval matching. The built-in checks exercise those behaviors on the sample data.
