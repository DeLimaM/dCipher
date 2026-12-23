# Looking at a GPU job

`-M medianav,mali=on,mali-dump=DIR` keeps the first 64 jobs: registers, and all the memory the GPU sees.

```mermaid
flowchart LR
    VM["Virtual unit"] --> JOB["«artifact»<br/>job-NNNN-gp.bin<br/>job-NNNN-pp.bin"]
    JOB --> S["summary:<br/>commands, states, textures"]
    JOB --> T["tiles:<br/>triangles under each tile"]
    JOB --> X["extract:<br/>shaders"]
    X --> LIMA["lima_disasm<br/>from Mesa"]
```

```sh
python3 -I vm/mali_dump.py summary DIR/job-0001-gp.bin
python3 -I vm/mali_dump.py tiles DIR/job-0002-pp.bin
python3 -I vm/mali_dump.py extract DIR/job-0001-gp.bin OUTDIR
vm/build_lima_disasm.sh        # once, from a Mesa release
```
