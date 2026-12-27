// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include "Opd2515KbdProto.h"
extern "C" {
#include "Tb710fuHid.h"
}

namespace tb710fu_keyboard {

// Use array references at the HID boundary. An eight-byte boot report must
// never decay to a pointer and be read as a nine-byte Pogo report.
using Report = uint8_t[TB710FU_HID_KEYBOARD_BYTES];
using Keys = uint8_t[opd2515_kbd::kKbdMaxKeys];
static_assert(sizeof(Report) == 2 + sizeof(Keys) + 1, "unexpected keyboard layout");

inline void encodeVirtual(Report &out, uint8_t mods, const Keys &keys)
{
    out[0] = mods;
    out[1] = 0u;
    memcpy(out + 2, keys, sizeof(keys));
    out[sizeof(out) - 1] = 0u; // Consumer controls belong to the physical cover.
}

enum class Source : uint8_t { None, Pogo, Virtual, Gesture, Console, Retry };

// One shared HID endpoint. A physical report can supersede a synthetic
// shortcut, but its delayed key-up must not release the physical keys.
// The caller holds the report lock across dispatch and owner publication.
struct SharedKeyboard {
    Source owner;
    bool releasePending;

    template <class Send>
    bool submit(Source source, const Report &report, Send send)
    {
        const Report empty = {};
        const bool release = memcmp(report, empty, sizeof(report)) == 0;
        if (source == Source::Retry) {
            // The worker may have observed a failed release before another
            // writer acquired the lock and superseded it.
            if (!release || !__atomic_load_n(&releasePending, __ATOMIC_RELAXED)) return false;
        } else if (release) {
            if (owner != source) return false;
        } else if (owner != Source::None && owner != source && source != Source::Pogo) {
            return false;
        }
        if (!send(report)) {
            if (release) __atomic_store_n(&releasePending, true, __ATOMIC_RELEASE);
            return false;
        }
        __atomic_store_n(&releasePending, false, __ATOMIC_RELEASE);
        owner = release ? Source::None : source;
        return true;
    }
};

enum class Action : uint8_t { Tap, Mode, Gesture, SetKeys, Clear };

struct Item {
    Action action;
    uint8_t mods;
    uint8_t usage;
    Keys keys;
};

// Protected by the queue lock, independently of the HID report lock.
struct Queue {
    static constexpr unsigned capacity = 64u;
    Item items[capacity];
    unsigned head, tail;

    bool empty() const { return head == tail; }

    bool push(const Item &item)
    {
        const unsigned next = (head + 1u) % capacity;
        // Reserve the final slot for a release even during a burst of taps.
        if (next == tail || ((next + 1u) % capacity == tail && item.action != Action::Clear))
            return false;
        items[head] = item;
        head = next;
        return true;
    }

    bool pop(Item &out)
    {
        if (empty()) return false;
        out = items[tail];
        tail = (tail + 1u) % capacity;
        return true;
    }
};

} // namespace tb710fu_keyboard
