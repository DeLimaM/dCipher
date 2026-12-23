# Values file (`values.txt`)

One record of 1024 bytes on the USB key, always in the same sectors. Format: `src/values.h`.

```mermaid
sequenceDiagram
    participant B as Board
    participant D as dash.exe
    loop every 50 ms, if frames came
        B->>B: next record
    end
    loop every 25 ms
        D->>B: read, no cache
        alt new number, whole record
            Note over D: shown
        else same number
            Note over D: ages: STALE, NO DATA
        else damaged
            Note over D: counted, previous one kept
        end
    end
```

```
DCV1 <seq>
<key> <value>
END <seq> <sum>
```

| Part | Rule |
|---|---|
| Lines | One value each, 1 to 11 printable characters; unknown keys skipped |
| Sum | Bytes before `END`, modulo 65536, 4 lowercase hex digits |
| End | Newlines up to 1024 bytes |
| Whole record | Same number in both lines, right sum, every line readable |

The keys are listed once, in `VALUE_LIST`: signals of `definitions.yaml`, and `link_*` for what the
[board says of itself](../key/live-values.md).

## Without the board

```sh
python3 -I tools/values_file.py write BUILD/key/values.txt                  # first record of the demo
python3 -I tools/values_file.py feed run/values.txt --rate 10 --seconds 60  # under Wine
python3 -I tools/values_file.py feed key.img --offset $(python3 -I tools/values_file.py find key.img)
```

The last one rewrites the record in the image of a key plugged into the [virtual unit](../vm/README.md).
