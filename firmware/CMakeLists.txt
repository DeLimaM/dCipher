cmake_minimum_required(VERSION 3.22)
# Tailscale components, outside Nextcloud (tools/fetch_tailnet.py). Without them, the firmware builds without live view.
set(tailnet_dir "$ENV{HOME}/.cache/voiture-ecu/third_party")
if(EXISTS "${tailnet_dir}/microlink/CMakeLists.txt")
    set(EXTRA_COMPONENT_DIRS "${tailnet_dir}")
endif()
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(slcan_bridge)
