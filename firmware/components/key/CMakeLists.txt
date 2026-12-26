# The MediaNav's USB key as an ESP-IDF component ("key"), built into the firmware of the board that serves it (README.md).
# DASH_EXE: the program the head unit runs (contract/README.md), by default the one dTour builds.
if(NOT DEFINED DASH_EXE)
    set(DASH_EXE "$ENV{HOME}/.cache/voiture-ecu/medianav-build/mips/dash.exe")
endif()
if(NOT EXISTS "${DASH_EXE}")
    message(FATAL_ERROR "${DASH_EXE} missing: build dTour first, or name a program with DASH_EXE (contract/README.md)")
endif()
# Embedded under the fixed name dash.exe, whatever the source file.
set(embedded "${CMAKE_CURRENT_BINARY_DIR}/dash.exe")
configure_file("${DASH_EXE}" "${embedded}" COPYONLY)

idf_component_register(SRCS "key_usb.c" "key_bus.c" "usb_descriptors.c" "core/keydisk.c" "core/probe.c" "core/record.c"
                            "core/keylive.c"
                       INCLUDE_DIRS "." "core"
                       REQUIRES buslink livecore
                       PRIV_REQUIRES tinyusb esp_timer esp_hw_support heap freertos log
                       EMBED_FILES "${embedded}"
                       # The descriptor and mass storage callbacks are only referenced from TinyUSB, linked after.
                       WHOLE_ARCHIVE)

# TinyUSB reads tusb_config.h from this folder.
idf_component_get_property(tusb_lib tinyusb COMPONENT_LIB)
target_include_directories(${tusb_lib} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
