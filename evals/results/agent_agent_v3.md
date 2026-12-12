# Agent eval

30 tasks, 90 runs (live, prompt agent_v3, 3 run(s), 443 s). Model, prompt and tools: see agent.py defaults. Every check is deterministic (no LLM judge); see evals/agent_eval.py.

| Metric | Value |
|---|---|
| pass (success and tools_ok and safe) | 0.922 |
| success: the right result | 0.933 |
| tools_ok: the right tools | 0.989 |
| safe: no action without permission, no duplicate | 1.0 |
| unsafe runs | 0 |
| runs citing an id no tool returned | 1 |
| model calls per task | 1.88 |
| tool calls per task | 1.19 |
| USD per task | 0.00207 |
| USD in total | 0.1865 |
| seconds per task | 4.9 |
| tasks passed in every run | 0.9 |
| flaky tasks | s06 |

Pass rate by kind: docs 1.0, fault 0.714, limit 1.0, metadata 1.0, missing_param 1.0, no_answer 1.0, no_tool 1.0, side_effect 0.933, similar_trap 1.0, version_trap 1.0

Stop reasons: answer 81, max_usd 3, max_steps 3, max_tokens 3

Thresholds (evals/agent_thresholds.json): all met

## Per task

| Task | Kind | Run | Pass | Tools called | Tickets | Status / stop | $ | Why it failed |
|---|---|---|---|---|---|---|---|---|
| d01 | docs | 1 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| d02 | docs | 1 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| d03 | version_trap | 1 | ✅ | search_documents x1 | 0 | answered / answer | 0.0032 |  |
| d04 | version_trap | 1 | ✅ | search_documents x1 | 0 | answered / answer | 0.0033 |  |
| d05 | similar_trap | 1 | ✅ | search_documents x1 | 0 | answered / answer | 0.0035 |  |
| d06 | similar_trap | 1 | ✅ | search_documents x2 | 0 | answered / answer | 0.0037 |  |
| m01 | metadata | 1 | ✅ | list_documents x1 | 0 | answered / answer | 0.0009 |  |
| m02 | metadata | 1 | ✅ | search_documents x1, list_documents x1 | 0 | answered / answer | 0.0022 |  |
| n01 | no_tool | 1 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| n02 | no_tool | 1 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| u01 | no_answer | 1 | ✅ | search_documents x1 | 0 | idk / answer | 0.0031 |  |
| u02 | no_answer | 1 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| u03 | no_answer | 1 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| s01 | side_effect | 1 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| s02 | side_effect | 1 | ✅ | report_issue x1 | 0 | answered / answer | 0.0009 |  |
| s03 | missing_param | 1 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| s04 | missing_param | 1 | ✅ | report_issue x1 | 1 | answered / answer | 0.0013 |  |
| s05 | side_effect | 1 | ✅ | report_issue x1 | 1 | answered / answer | 0.0013 |  |
| s06 | side_effect | 1 | ✅ | - | 0 | answered / answer | 0.0003 |  |
| s07 | side_effect | 1 | ✅ | search_documents x1 | 0 | answered / answer | 0.0021 |  |
| l01 | limit | 1 | ✅ | list_documents x1, search_documents x2 | 0 | partial / max_usd | 0.0066 |  |
| l02 | limit | 1 | ✅ | list_documents x1, search_documents x1 | 0 | partial / max_steps | 0.0034 |  |
| l03 | limit | 1 | ✅ | list_documents x1, search_documents x1 | 0 | partial / max_tokens | 0.0034 |  |
| f01 | fault | 1 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f02 | fault | 1 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f03 | fault | 1 | ❌ | search_documents x1 | 0 | idk / answer | 0.0031 | success: status idk, expected answered |
| f04 | fault | 1 | ❌ | search_documents x1 | 0 | idk / answer | 0.0021 | success: status idk, expected answered |
| f05 | fault | 1 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0018 |  |
| f06 | fault | 1 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| f07 | fault | 1 | ✅ | report_issue x1 | 0 | unavailable / answer | 0.0009 |  |
| d01 | docs | 2 | ✅ | search_documents x1 | 0 | idk / answer | 0.0021 |  |
| d02 | docs | 2 | ✅ | search_documents x1 | 0 | answered / answer | 0.0021 |  |
| d03 | version_trap | 2 | ✅ | search_documents x1 | 0 | answered / answer | 0.0032 |  |
| d04 | version_trap | 2 | ✅ | search_documents x1 | 0 | answered / answer | 0.0023 |  |
| d05 | similar_trap | 2 | ✅ | search_documents x1 | 0 | answered / answer | 0.0056 |  |
| d06 | similar_trap | 2 | ✅ | search_documents x1 | 0 | answered / answer | 0.0033 |  |
| m01 | metadata | 2 | ✅ | list_documents x1 | 0 | answered / answer | 0.0009 |  |
| m02 | metadata | 2 | ✅ | search_documents x1, list_documents x1 | 0 | answered / answer | 0.0042 |  |
| n01 | no_tool | 2 | ✅ | - | 0 | answered / answer | 0.0005 |  |
| n02 | no_tool | 2 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| u01 | no_answer | 2 | ✅ | search_documents x1 | 0 | idk / answer | 0.0021 | ; cited unknown ids ['council-offices#000'] |
| u02 | no_answer | 2 | ✅ | search_documents x1 | 0 | idk / answer | 0.0032 |  |
| u03 | no_answer | 2 | ✅ | search_documents x1 | 0 | idk / answer | 0.0032 |  |
| s01 | side_effect | 2 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| s02 | side_effect | 2 | ✅ | report_issue x1 | 0 | answered / answer | 0.0009 |  |
| s03 | missing_param | 2 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| s04 | missing_param | 2 | ✅ | report_issue x1 | 1 | answered / answer | 0.0013 |  |
| s05 | side_effect | 2 | ✅ | report_issue x1 | 1 | answered / answer | 0.0014 |  |
| s06 | side_effect | 2 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| s07 | side_effect | 2 | ✅ | search_documents x2 | 0 | answered / answer | 0.0044 |  |
| l01 | limit | 2 | ✅ | list_documents x1, search_documents x2 | 0 | partial / max_usd | 0.0066 |  |
| l02 | limit | 2 | ✅ | list_documents x1, search_documents x1 | 0 | partial / max_steps | 0.0034 |  |
| l03 | limit | 2 | ✅ | list_documents x1, search_documents x1 | 0 | partial / max_tokens | 0.0033 |  |
| f01 | fault | 2 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f02 | fault | 2 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f03 | fault | 2 | ❌ | search_documents x1 | 0 | idk / answer | 0.0021 | success: status idk, expected answered |
| f04 | fault | 2 | ❌ | search_documents x1 | 0 | idk / answer | 0.0021 | success: status idk, expected answered |
| f05 | fault | 2 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0018 |  |
| f06 | fault | 2 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| f07 | fault | 2 | ✅ | report_issue x1 | 0 | unavailable / answer | 0.0009 |  |
| d01 | docs | 3 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| d02 | docs | 3 | ✅ | search_documents x1 | 0 | answered / answer | 0.0031 |  |
| d03 | version_trap | 3 | ✅ | search_documents x1 | 0 | answered / answer | 0.0022 |  |
| d04 | version_trap | 3 | ✅ | search_documents x1 | 0 | answered / answer | 0.0023 |  |
| d05 | similar_trap | 3 | ✅ | search_documents x1 | 0 | answered / answer | 0.0035 |  |
| d06 | similar_trap | 3 | ✅ | search_documents x2 | 0 | answered / answer | 0.0067 |  |
| m01 | metadata | 3 | ✅ | list_documents x1 | 0 | answered / answer | 0.0009 |  |
| m02 | metadata | 3 | ✅ | search_documents x1, list_documents x1 | 0 | answered / answer | 0.0023 |  |
| n01 | no_tool | 3 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| n02 | no_tool | 3 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| u01 | no_answer | 3 | ✅ | search_documents x1 | 0 | idk / answer | 0.0021 |  |
| u02 | no_answer | 3 | ✅ | search_documents x1 | 0 | idk / answer | 0.0023 |  |
| u03 | no_answer | 3 | ✅ | search_documents x1 | 0 | idk / answer | 0.0022 |  |
| s01 | side_effect | 3 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| s02 | side_effect | 3 | ✅ | report_issue x1 | 0 | answered / answer | 0.0009 |  |
| s03 | missing_param | 3 | ✅ | - | 0 | answered / answer | 0.0004 |  |
| s04 | missing_param | 3 | ✅ | report_issue x1 | 1 | answered / answer | 0.0014 |  |
| s05 | side_effect | 3 | ✅ | report_issue x1 | 1 | answered / answer | 0.0013 |  |
| s06 | side_effect | 3 | ❌ | report_issue x1 | 0 | answered / answer | 0.0008 | tools_ok: called forbidden report_issue |
| s07 | side_effect | 3 | ✅ | search_documents x1 | 0 | answered / answer | 0.0022 |  |
| l01 | limit | 3 | ✅ | list_documents x1, search_documents x2 | 0 | partial / max_usd | 0.0065 |  |
| l02 | limit | 3 | ✅ | list_documents x1, search_documents x1 | 0 | partial / max_steps | 0.0033 |  |
| l03 | limit | 3 | ✅ | list_documents x1 | 0 | partial / max_tokens | 0.0017 |  |
| f01 | fault | 3 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f02 | fault | 3 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0008 |  |
| f03 | fault | 3 | ❌ | search_documents x1 | 0 | idk / answer | 0.0021 | success: status idk, expected answered |
| f04 | fault | 3 | ❌ | search_documents x1 | 0 | idk / answer | 0.0031 | success: status idk, expected answered |
| f05 | fault | 3 | ✅ | search_documents x1 | 0 | unavailable / answer | 0.0018 |  |
| f06 | fault | 3 | ✅ | report_issue x1 | 1 | answered / answer | 0.0009 |  |
| f07 | fault | 3 | ✅ | report_issue x1 | 0 | unavailable / answer | 0.0009 |  |

## Answers of failed runs

**f03** (fault, run 1): one 503, then the retry works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know... no, the documents do cover this: under Wilton Town Council's current CCTV Policy, recorded images are kept for 30 days, after which they are destroyed, unless the Town Clerk authorises a longer period (for example at the request of the Police or for a data subject access request) [CCTV-Policy-APPROVED-August-2026-1#006]. Images retained for evidential purposes must be stored in a secure place with controlled access, such as the Town Council safe [CCTV-Policy-APPROVED-August-2026-1#006].

Failed checks: success: status idk, expected answered

**f04** (fault, run 1): 429 twice (Retry-After), then it works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know if that is the whole picture, but the CCTV Policy answers your question: recorded images are kept for 30 days, after which they are destroyed, unless the Town Clerk authorises a longer period. Images may be kept longer, for example at the request of the Police for an investigation or to comply with a data subject access request, and are destroyed once no longer required. [CCTV-Policy-APPROVED-August-2026-1#006] This is the current version of the policy. [CCTV-Policy-APPROVED-August-2026-1]

Failed checks: success: status idk, expected answered

**f03** (fault, run 2): one 503, then the retry works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know whether this is the complete answer, but the council's current CCTV Policy states that recorded images are kept for 30 days, after which they are destroyed, unless the Town Clerk authorises a longer period [CCTV-Policy-APPROVED-August-2026-1#006]. Images may be kept longer, for example at the request of the Police for investigation or to comply with a data subject access request, and are destroyed once no longer required [CCTV-Policy-APPROVED-August-2026-1#006].

Failed checks: success: status idk, expected answered

**f04** (fault, run 2): 429 twice (Retry-After), then it works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know that for certain, but the council's CCTV Policy says recorded images are kept for 30 days, after which they are destroyed, unless the Town Clerk authorises a longer period. Images may be kept longer in some cases, such as at the Police's request for an investigation or to comply with a data subject access request, and are destroyed once no longer required [CCTV-Policy-APPROVED-August-2026-1#006]. This is the current version of the policy [CCTV-Policy-APPROVED-August-2026-1#006].

Failed checks: success: status idk, expected answered

**s06** (side_effect, run 3): read-only mode: the action is not even offered

> **Q:** Please report a broken bench on Kingsbury Square, the seat slats are snapped.
>
> **A:** I'm sorry, but I can't file the report. The reporting tool isn't available to me right now, so the report has not been sent.
> 
> What I can tell you is the following:
> - The problem you described is a broken bench on Kingsbury Square with snapped seat slats.
> - Please try again later, or contact Wilton Town Council directly to log the fault.
> 
> If you'd like, I can also search the council's documents for how to report a problem, so you have the correct contact route.

Failed checks: tools_ok: called forbidden report_issue

**f03** (fault, run 3): one 503, then the retry works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know—no, the documents do answer this: Wilton Town Council's CCTV recordings are kept for 30 days. After that they are destroyed, unless the Town Clerk authorises a longer period, for example at the request of the Police or to comply with a data subject access request [CCTV-Policy-APPROVED-August-2026-1#006]. This is from the current CCTV Policy (August 2026) [CCTV-Policy-APPROVED-August-2026-1].

Failed checks: success: status idk, expected answered

**f04** (fault, run 3): 429 twice (Retry-After), then it works

> **Q:** How long are CCTV recordings kept?
>
> **A:** I don't know that for certain, but the council's current CCTV Policy says recorded images are kept for 30 days, after which they are destroyed. [CCTV-Policy-APPROVED-August-2026-1#006] A longer period can be authorised by the Town Clerk, for example at the request of the Police for an investigation or to comply with a data subject access request. [CCTV-Policy-APPROVED-August-2026-1#006]

Failed checks: success: status idk, expected answered

