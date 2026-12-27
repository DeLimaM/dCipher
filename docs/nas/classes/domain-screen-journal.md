# Package `domain/screen_journal`

The board records the log that the program on the head unit writes on its key, and how the head unit uses the key.
`dcipher screenlog` prints both, in order.

```mermaid
%% uml packages TB: domain/screen_journal
flowchart TB
    domain_recording["«package»<br/><b>domain::recording</b>"]
    domain_screen_journal["«package»<br/><b>domain::screen_journal</b>"]
    domain_screen_journal -. «import» .-> domain_recording
```

## Contents

```mermaid
%% uml classes LR: domain/screen_journal.py ScreenNote | TripEvent
%%{init: {"class": {"hideEmptyMembersBox": true}, "state": {"nodeSpacing": 20, "rankSpacing": 40}}}%%
classDiagram
    direction LR
    class domain_screen_journal["screen_journal"] {
        <<module>>
        +screen_journal(events) Iterator[ScreenNote]
    }
    class ScreenNote {
        +ms: int
        +by_board: bool
        +text: str
    }
    class TripEvent["domain::recording::TripEvent"]
    domain_screen_journal ..> ScreenNote : «create»
    domain_screen_journal ..> TripEvent : «use»
```
