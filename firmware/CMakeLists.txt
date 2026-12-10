cmake_minimum_required(VERSION 3.22)
# Tailscale components, outside Nextcloud (tools/fetch_tailnet.py): the board's only way to the NAS.
set(tailnet_dir "$ENV{HOME}/.cache/voiture-ecu/third_party")
if(NOT EXISTS "${tailnet_dir}/microlink/CMakeLists.txt")
    message(FATAL_ERROR "Tailscale components missing: run .venv/bin/python firmware/tools/fetch_tailnet.py")
endif()
# The MediaNav key (../medianav/key) and TinyUSB under it, outside Nextcloud at a pinned version (medianav/key/README.md).
set(tinyusb_dir "$ENV{HOME}/.cache/voiture-ecu/components/tinyusb")
if(NOT EXISTS "${tinyusb_dir}/CMakeLists.txt")
    message(FATAL_ERROR "${tinyusb_dir} missing: see medianav/key/README.md")
endif()
set(EXTRA_COMPONENT_DIRS "${tailnet_dir}" "${CMAKE_CURRENT_LIST_DIR}/../medianav/key" "${tinyusb_dir}")
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# The only version number: in the image's esp_app_desc_t (FW_VERSION, status, trip headers, update manifest).
# No spaces (XI line of the USB service).
set(PROJECT_VER "auto-43-wican")
# Rollback test image (README.md), built when DCIPHER_ROLLBACK_TEST is set (idf.sh then uses its own build directory):
# same code except that it never confirms itself, so the bootloader must go back to the previous image at the next
# restart. Its version says so, and the board never installs it again once rolled back.
if(NOT "$ENV{DCIPHER_ROLLBACK_TEST}" STREQUAL "")
    string(APPEND PROJECT_VER "-rbtest")
    idf_build_set_property(COMPILE_DEFINITIONS "DCIPHER_ROLLBACK_TEST=1" APPEND)
endif()
project(slcan_bridge)
