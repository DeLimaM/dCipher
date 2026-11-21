cmake_minimum_required(VERSION 3.22)
# Tailscale components, outside Nextcloud (tools/fetch_tailnet.py). Without them, the firmware builds without live view.
set(tailnet_dir "$ENV{HOME}/.cache/voiture-ecu/third_party")
if(EXISTS "${tailnet_dir}/microlink/CMakeLists.txt")
    set(EXTRA_COMPONENT_DIRS "${tailnet_dir}")
endif()
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
# The only version number: in the image's esp_app_desc_t (FW_VERSION, status, trip headers, update manifest).
# No spaces (XI line of the USB service).
set(PROJECT_VER "auto-28-wican")
project(slcan_bridge)
