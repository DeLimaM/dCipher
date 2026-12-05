/*
 * The raw bus from the WiCAN over ESP-NOW (firmware/components/buslink): the key listens for the WiCAN alone, paired
 * and encrypted with the secret key.sh builds in, and looks for its channel. ESP-NOW's receive callback (Wi-Fi task,
 * core 1) hands each packet to the key's decoding (../../key/key_bus.h), whose task follows the channel through the
 * hooks given here.
 */
#ifndef LINK_H
#define LINK_H

/* Once, after key_usb_start. Without memory or Wi-Fi, the key goes on without the link and says so in its log. */
void link_start(void);

#endif
