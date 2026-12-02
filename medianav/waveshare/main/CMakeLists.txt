# dash.exe from the MIPS build of medianav/ (`make` there); DASH_EXE to take another program.
if(NOT DEFINED DASH_EXE)
    set(DASH_EXE "$ENV{HOME}/.cache/voiture-ecu/medianav-build/mips/dash.exe")
endif()
if(NOT EXISTS "${DASH_EXE}")
    message(FATAL_ERROR "${DASH_EXE} missing: run make in medianav/ first")
endif()
# Embedded under the fixed name dash.exe, whatever the source file.
set(embedded "${CMAKE_CURRENT_BINARY_DIR}/dash.exe")
configure_file("${DASH_EXE}" "${embedded}" COPYONLY)

# The raw bus from the WiCAN: the same packet format as the WiCAN's firmware (firmware/components/buslink), decoded by
# the NAS's decoding core (firmware/components/livecore).
set(buslink "${CMAKE_CURRENT_SOURCE_DIR}/../../../firmware/components/buslink")
set(livecore "${CMAKE_CURRENT_SOURCE_DIR}/../../../firmware/components/livecore")
# Its MAC and the shared secret: written by key.sh, outside the repository.
set(link_config "${CMAKE_BINARY_DIR}/generated/link_config.h")
if(NOT EXISTS "${link_config}")
    message(FATAL_ERROR "${link_config} missing: build with key.sh")
endif()

idf_component_register(SRCS "main.c" "link.c" "usb_descriptors.c" "../core/keydisk.c" "../core/probe.c"
                            "../core/record.c" "../core/keylive.c" "${buslink}/buslink.c" "${livecore}/livecore.c"
                       INCLUDE_DIRS "." "../core" "${buslink}/include" "${livecore}/include"
                                    "${CMAKE_BINARY_DIR}/generated"
                       PRIV_REQUIRES tinyusb esp_timer esp_hw_support heap freertos log nvs_flash esp_wifi esp_event
                                     esp_netif
                       EMBED_FILES "${embedded}"
                       # The descriptor callbacks are only referenced from TinyUSB, linked after main.
                       WHOLE_ARCHIVE)

# value * factor + offset rounded twice, as Python does: never fused into one multiply-add (as in its own component)
set_source_files_properties("${livecore}/livecore.c" TARGET_DIRECTORY ${COMPONENT_LIB}
                            PROPERTIES COMPILE_OPTIONS "-ffp-contract=off")

# TinyUSB reads tusb_config.h from this folder.
idf_component_get_property(tusb_lib tinyusb COMPONENT_LIB)
target_include_directories(${tusb_lib} PRIVATE "${CMAKE_CURRENT_SOURCE_DIR}")
set(KEY_READ_ONLY 0 CACHE STRING "1: the key is shown write protected")
set(KEY_DEMO 0 CACHE STRING "1: values.txt holds the demo drive instead of the values decoded from the bus")
target_compile_definitions(${COMPONENT_LIB} PRIVATE KEY_READ_ONLY=${KEY_READ_ONLY} KEY_DEMO=${KEY_DEMO})
