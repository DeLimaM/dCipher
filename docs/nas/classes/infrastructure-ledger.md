# Package `infrastructure/ledger`

Where the cutting of each card stands: `data/cuts/<card>.json`.

```mermaid
%% uml packages TB: infrastructure/ledger
flowchart TB
    application_trips["«package»<br/><b>application::trips</b>"]
    domain_cutting["«package»<br/><b>domain::cutting</b>"]
    domain_dating["«package»<br/><b>domain::dating</b>"]
    infrastructure_files["«package»<br/><b>infrastructure::files</b>"]
    infrastructure_ledger["«package»<br/><b>infrastructure::ledger</b>"]
    infrastructure_ledger -. «import» .-> application_trips
    infrastructure_ledger -. «import» .-> domain_cutting
    infrastructure_ledger -. «import» .-> domain_dating
    infrastructure_ledger -. «import» .-> infrastructure_files
```

## Contents

```mermaid
%% uml classes LR: CutLedgerFolder | CutState ResumePoint
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class CutLedgerFolder {
        +read(card: str) CutState
        +save(card: str, state: CutState)
    }
    class CutState["application::trips::CutState"]
    class ResumePoint["domain::cutting::ResumePoint"]
    CutLedgerFolder ..> CutState : «create»
    CutLedgerFolder ..> ResumePoint : «create»
```
