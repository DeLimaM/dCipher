# Running a program without Windows CE (`tools/cerun.py`)

QEMU runs the MIPS program; Python answers every system call it makes.

```mermaid
sequenceDiagram
    participant T as Test
    participant C as cerun.py
    participant P as Program, in QEMU
    T->>C: program, files, messages, conditions
    C->>P: starts
    loop until it ends
        P->>C: call of COREDLL
        C->>C: checks it, records it
        C-->>P: answer
    end
    C-->>T: Report: calls, texts drawn, files written
```

```sh
python3 -I tools/cerun.py BUILD/mips/hello.exe --tap 400,240
python3 -I tools/cerun.py BUILD/mips/probe.exe --file BUILD/probe.dat='\MD\probe.dat'
python3 -I tools/cerun.py BUILD/mips/winprobe.exe --scenes --messages 'timer*6,tap:10:30'
```

| Checks | Does not check |
|---|---|
| Program headers, imports, relocations | Drivers of the unit |
| Calling convention, order of the calls | Time (16 ms a call) |
| Texts drawn, files written | Touch, real drawing |

## A run stops when the program

- calls a function that is not emulated;
- writes outside its own folder, or opens a registry key for writing;
- touches a window that is not its own.

## Making things go wrong

`Conditions`, from Python: windows and colours of other programs (`scenes`), files that change or vanish, key pulled out,
full folder, failed calls, program left waiting (`waits`).

For what this cannot show, there is the [virtual unit](../vm/README.md).
