/* Pins of the WiCAN Pro used by more than one file of the hardware layer (board*.c only; board.h for the rest). */
#pragma once

#include "driver/gpio.h"

#define BOARD_CAN_TX GPIO_NUM_2
#define BOARD_CAN_RX GPIO_NUM_1
/* 4-bit SDMMC microSD reader (wican-fw v4.52p hw_config.h): whole-bus archive (archive.c). */
#define BOARD_SD_CLK GPIO_NUM_21
#define BOARD_SD_CMD GPIO_NUM_47
#define BOARD_SD_D0 GPIO_NUM_14
#define BOARD_SD_D1 GPIO_NUM_13
#define BOARD_SD_D2 GPIO_NUM_12
#define BOARD_SD_D3 GPIO_NUM_48
#define BOARD_SD_DETECT GPIO_NUM_40
