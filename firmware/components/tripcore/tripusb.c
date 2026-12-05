#include "tripusb.h"

tu_mode_t tu_boot_mode(uint32_t mark)
{
    return mark == TU_BRIDGE_MARK ? TU_BRIDGE : TU_KEY;
}

bool tu_bridge_request(uint8_t request_type, uint8_t request, uint16_t value, uint16_t index, uint16_t length)
{
    return request_type == TU_REQUEST_TYPE && request == TU_REQUEST_BRIDGE && value == TU_BRIDGE_VALUE && index == 0 &&
           length == 0;
}

bool tu_key_in_use(bool mounted, bool suspended)
{
    return mounted && !suspended;
}
