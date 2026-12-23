# Parts of the Au1300 (`vm/medianav.c`)

Only what the unit's kernel touches. Everything else reads as zero and is logged under `-d unimp`: the kernel itself
says what to model next.

```mermaid
flowchart TB
    CPU["«device»<br/>MIPS 24Kf, identity of the Au1300"] --> BUS["System bus"]
    BUS --> CORE["RAM 256 MiB, pools 128 MiB<br/>GPINT interrupts<br/>clocks, RTC"]
    BUS --> SHOW["LCD controller<br/>PSC3: touch<br/>PSC0, PSC2: audio"]
    BUS --> DATA["SD0, DDMA: eMMC<br/>EHCI, OHCI: USB<br/>UARTs"]
```

| Part | What matters |
|---|---|
| LCD | Frame flags at 60 Hz: the display driver waits for them before it shows a frame |
| UARTs | UART1: [MICOM](micom.md); UART2: debug output, third `-serial` |
| Touch | Left button of the pointer; a press lasts 100 ms at least, so that no click is lost |
| Audio | Data dropped at the real rate; its driver has to start, or USB does not |
| Rear camera and other SMBus devices | No answer, their drivers carry on |

## A change made to QEMU itself

The idle loop of the kernel turns interrupts back on in the delay slot of a jump. QEMU 8.2 only noticed at the next timer
event, late enough to stall the [eMMC](storage.md). `qemu-mips-delay-slot-exit.patch` makes it look at once.
