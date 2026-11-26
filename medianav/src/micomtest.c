/*
 * Talks to the MICOM over COM2: the way MicomManager.exe does, and logs every answer in hex, for the MICOM
 * responder of the virtual unit (medianav/vm, micom=on) and its test. Virtual unit only: it writes an item, which on
 * the unit would reach the real microcontroller; the Makefile keeps it off the USB key. Exchanges, in order:
 *   ack     command manager 1, group 1, 0xFF (MicomManager's heartbeat): the acknowledgement
 *   read    3 bytes of item 2:0x10
 *   short   6 bytes of the same item: its 3 bytes, then zeros
 *   missing 4 bytes of item 2:0x40, absent from the table, twice (missing, again): zeros
 *   long    40 bytes of item 3:0x30, more than the 16-byte receive FIFO
 *   write   2 bytes to item 2:0x20, then readback, 2 bytes of it
 *   boot    command manager 1, group 1, 0 (MicomManager's boot poll): acknowledgement and boot frame
 *   badxor  a frame with a wrong XOR: nothing
 * Frame: 0xAA, (manager << 4) | group, command, length, payload, XOR of the previous bytes.
 */
#include "app.h"
#include "log.h"

#define READ_WAIT_MS 500

static HANDLE port;

static void send_frame(unsigned manager, unsigned group, unsigned command, const BYTE *payload, unsigned length,
                       int spoil)
{
    BYTE frame[64];
    frame[0] = 0xaa;
    frame[1] = (BYTE)((manager << 4) | group);
    frame[2] = (BYTE)command;
    frame[3] = (BYTE)length;
    BYTE sum = 0;
    for (unsigned i = 0; i < length; i++)
        frame[4 + i] = payload[i];
    for (unsigned i = 0; i < 4 + length; i++)
        sum ^= frame[i];
    frame[4 + length] = (BYTE)(sum ^ spoil);
    DWORD written = 0;
    WriteFile(port, frame, 5 + length, &written, NULL);
}

static void item_payload(BYTE *payload, unsigned item)
{
    payload[0] = (BYTE)item;
    payload[1] = (BYTE)(item >> 8);
    payload[2] = (BYTE)(item >> 16);
    payload[3] = (BYTE)(item >> 24);
}

/* Reads up to `wanted` bytes (fewer when the port stays silent for READ_WAIT_MS) and logs them as "name: hex". */
static void expect(const char *name, unsigned wanted)
{
    static const char digits[] = "0123456789abcdef";
    BYTE answer[128];
    unsigned got = 0;
    while (got < wanted && got < sizeof(answer)) {
        DWORD count = 0;
        if (!ReadFile(port, answer + got, wanted - got, &count, NULL) || !count)
            break;
        got += count;
    }
    char line[16 + 3 * sizeof(answer)];
    unsigned at = 0;
    while (name[at]) {
        line[at] = name[at];
        at++;
    }
    line[at++] = ':';
    for (unsigned i = 0; i < got; i++) {
        line[at++] = ' ';
        line[at++] = digits[answer[i] >> 4];
        line[at++] = digits[answer[i] & 15];
    }
    line[at] = 0;
    log_line(line);
}

int app_main(HINSTANCE instance)
{
    (void)instance;
    log_init(L"\\MD\\micomtest.log");
    log_line("start");
    port = CreateFileW(L"COM2:", GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
    if (port == INVALID_HANDLE_VALUE) {
        log_line("COM2: open failed");
        return 1;
    }
    COMMTIMEOUTS timeouts = {0, 0, READ_WAIT_MS, 0, 0};
    SetCommTimeouts(port, &timeouts);
    BYTE payload[8];

    send_frame(1, 1, 0xff, NULL, 0, 0);
    expect("ack", 1);

    item_payload(payload, 0x10);
    send_frame(2, 5, 3, payload, 4, 0);
    expect("read", 5 + 3);
    send_frame(2, 5, 6, payload, 4, 0);
    expect("short", 5 + 6);

    item_payload(payload, 0x40);
    send_frame(2, 5, 4, payload, 4, 0);
    expect("missing", 5 + 4);
    send_frame(2, 5, 4, payload, 4, 0);
    expect("again", 5 + 4);

    item_payload(payload, 0x30);
    send_frame(3, 5, 40, payload, 4, 0);
    expect("long", 5 + 40);

    item_payload(payload, 0x20);
    payload[4] = 0x12;
    payload[5] = 0x34;
    send_frame(2, 6, 2, payload, 6, 0);
    expect("write", 1);
    send_frame(2, 5, 2, payload, 4, 0);
    expect("readback", 5 + 2);

    send_frame(1, 1, 0, NULL, 0, 0);
    expect("boot", 1 + 5 + 2);

    send_frame(1, 1, 0xff, NULL, 0, 0x55);
    expect("badxor", 1);

    CloseHandle(port);
    log_line("exit");
    return 0;
}
