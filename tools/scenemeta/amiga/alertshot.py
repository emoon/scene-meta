"""Is a screenshot a Guru Meditation, a task-held / Software Failure
requester, a Kickstart 2.x/3.x System Request window, or Kickstart 2.x/3.x's
animated Insert-Floppy boot screen?

exec's alert box is red text on a dark background in the top band of the screen, and it
blinks: the screen changes every second or so with bitplanes on, which the
verdict would otherwise count as a demo playing. That false activity can
also make the verdict disregard a correctly read LastAlert as an alert
the demo survived. Both screen layouts are recognized by their words.

Kickstart 1.x shows a recoverable alert above the screen it found, pushed
down: the AmigaDOS window is still there. A demo's own picture can be red on
black in the same place, so that box is known by its words, "Guru
Meditation #", matched against a template mask. So is the alert it shows
there for a task that crashed, "Software error - task held".

Kickstart 1.x's "Software error - task held" requester (Intuition's
AutoRequest for a task that crashed) leaves LastAlert at -1 as well. It is
a fixed window in the top-left corner whatever the palette, so its three
lines of text are matched against a template mask.

Kickstart 2.x/3.x's Insert-Floppy boot screen animates the floppy sliding
into the drive, which also changes the screen continuously with bitplanes on.
Its static purple backdrop and "Commodore-Amiga, Inc." line are matched
against a template mask.
"""

import collections
import itertools
import struct
import zlib

from .png import rows as _rows


def _mask(*rows):
    return tuple(int(row, 16) for row in rows)


GURU_BOX = (216, 86, 352, 100)  # x0, y0, x1, y1 around "Guru Meditation #"
ALERT_MATCH = 0.8               # intersection / union of red ink and template
# One row per line of the words as they are above a screen (a box with
# nothing beneath is drawn wider), one bit per pixel, 1 = ink.
GURU_MASK = tuple(int(row, 16) for row in (
    "0f0000000020800386020002060000001b",
    "0f0000000020800386020002060000001b",
    "198000000031800180060006000000001b",
    "198000000031800180060006000000001b",
    "3019bb19803b8f0d8e0f8f0f8e0f1f003f",
    "3019bb19803b8f0d8e0f8f0f8e0f1f003f",
    "33999d99803f999b86060186061999801b",
    "33999d99803f999b86060186061999801b",
    "3199999980359f9986060786061999803f",
    "3199999980359f9986060786061999803f",
    "199998198031981986069986861999801b",
    "199998198031981986069986861999801b",
    "0f8efc0ec0318f0ecf030ec30f0f19801b",
    "0f8efc0ec0318f0ecf030ec30f0f19801b",
))

# The same words on the standalone Guru screen: ten output pixels per
# character rather than eight. Captured from Copy Party (252140) on KS1.3;
# its post-reset background is #101010, not black.
GURU_WIDE_BOX = (216, 86, 386, 100)
GURU_WIDE_MASK = tuple(int(row, 16) for row in (
    "01f00000000001020001c0c010000100c0000000033",
    "01f00000000001020001c0c010000100c0000000033",
    "03180000000001860000c0003000030000000000033",
    "03180000000001860000c0003000030000000000033",
    "06018c7718c001ce1f0ec1c07c3e07c1c07c3f0007f",
    "06018c7718c001ce1f0ec1c07c3e07c1c07c3f0007f",
    "06398c3998c001fe3199c0c030030300c0c63180033",
    "06398c3998c001fe3199c0c030030300c0c63180033",
    "06198c3198c001b63f98c0c0301f0300c0c6318007f",
    "06198c3198c001b63f98c0c0301f0300c0c6318007f",
    "03198c3018c001863018c0c032630320c0c63180033",
    "03198c3018c001863018c0c032630320c0c63180033",
    "01f8f6780f6001861f0f61e01c3d81c1e07c3180033",
    "01f8f6780f6001861f0f61e01c3d81c1e07c3180033",
))
# Kickstart 2.x/3.x dead-end alert: "Software Failure." on line 1.
# Captured black-box from Amiberry (a1200, Alert(0x80000004)).
SOFTWARE_FAILURE_BOX = (114, 56, 250, 70)
SOFTWARE_FAILURE_MASK = tuple(int(row, 16) for row in (
    "3c001c3000000000007e00181800000000",
    "3c001c3000000000007e00181800000000",
    "6600303000000000006000001800000000",
    "6600303000000000006000001800000000",
    "703c7c7cc63c7c3c00603c1818667c3c00",
    "703c7c7cc63c7c3c00603c1818667c3c00",
    "3c663030c6066666007806181866666600",
    "3c663030c6066666007806181866666600",
    "0e663030d63e607e00603e181866607e00",
    "0e663030d63e607e00603e181866607e00",
    "66663030fe666060006066181866606018",
    "66663030fe666060006066181866606018",
    "3c3c301c6c3e603c00603e0c0c3e603c18",
    "3c3c301c6c3e603c00603e0c0c3e603c18",
))
# Kickstart 1.x recoverable alert: "Recoverable Alert." on line 1 (8px/char).
RECOVERABLE_ALERT_BOX = (114, 56, 258, 70)
RECOVERABLE_ALERT_MASK = tuple(int(row, 16) for row in (
    "fc00000000000000e0380000183800000800",
    "fc00000000000000e0380000183800000800",
    "6600000000000000601800003c1800001800",
    "6600000000000000601800003c1800001800",
    "663c3c3c663cec3c6c183c003c183cec3e00",
    "663c3c3c663cec3c6c183c003c183cec3e00",
    "7c6666666666760676186600661866761800",
    "7c6666666666760676186600661866761800",
    "6c7e6066667e661e66187e007e187e661800",
    "6c7e6066667e661e66187e007e187e661800",
    "666066663c60606666186000c31860601a18",
    "666066663c60606666186000c31860601a18",
    "e33c3c3c183cf03b3c3c3c00c33c3cf00c18",
    "e33c3c3c183cf03b3c3c3c00c33c3cf00c18",
))
# Kickstart 1.x standalone dead-end alert: "Software Failure." on line 1 (10px/char).
SOFTWARE_FAILURE_WIDE_BOX = (116, 56, 286, 70)
SOFTWARE_FAILURE_WIDE_MASK = tuple(int(row, 16) for row in (
    "1f0000f0100000000000001fe000301c00000000000",
    "1f0000f0100000000000001fe000301c00000000000",
    "31800198300000000000000c6000000c00000000000",
    "31800198300000000000000c6000000c00000000000",
    "3807c1807c618f87707c000c03e0700c18c7707c000",
    "3807c1807c618f87707c000c03e0700c18c7707c000",
    "0e0c63c0306d80c398c6000f8030300c18c398c6000",
    "0e0c63c0306d80c398c6000f8030300c18c398c6000",
    "038c6180306d87c318fe000c01f0300c18c318fe000",
    "038c6180306d87c318fe000c01f0300c18c318fe000",
    "318c6180323318c300c0000c0630300c18c300c00c0",
    "318c6180323318c300c0000c0630300c18c300c00c0",
    "1f07c3c01c330f67807c001f03d8781e0f67807c0c0",
    "1f07c3c01c330f67807c001f03d8781e0f67807c0c0",
))
# Kickstart 1.x dead-end alert above a screen: "Software Failure." (8px/char).
SOFTWARE_FAILURE_KS1_BOX = (115, 56, 247, 70)
SOFTWARE_FAILURE_KS1_MASK = tuple(int(row, 16) for row in (
    "780038100000000001fc0030700000000",
    "780038100000000001fc0030700000000",
    "cc006c300000000000cc0000300000000",
    "cc006c300000000000cc0000300000000",
    "e078607cc679d87800c0787030cdd8780",
    "e078607cc679d87800c0787030cdd8780",
    "70ccf030d60ceccc00f00c3030cceccc0",
    "70ccf030d60ceccc00f00c3030cceccc0",
    "1ccc6030d63cccfc00c03c3030ccccfc0",
    "1ccc6030d63cccfc00c03c3030ccccfc0",
    "cccc60346cccc0c000c0cc3030ccc0c03",
    "cccc60346cccc0c000c0cc3030ccc0c03",
    "7878f0186c77e07801e076787877e0783",
    "7878f0186c77e07801e076787877e0783",
))
# Kickstart 2.x/3.x amber recoverable alert: "Recoverable Alert." (8px/char).
# Captured black-box from Amiberry (KS 2.04/3.0/3.1, 307283).
RECOVERABLE_ALERT_KS2_BOX = (115, 56, 255, 70)
RECOVERABLE_ALERT_KS2_MASK = _mask(
    "f800000000000000c030000078300000600",
    "f800000000000000c030000078300000600",
    "cc00000000000000c0300000cc300000600",
    "cc00000000000000c0300000cc300000600",
    "cc787878cc78f878f8307800cc3078f8f80",
    "cc787878cc78f878f8307800cc3078f8f80",
    "f8ccc0cccccccc0ccc30cc00fc30cccc600",
    "f8ccc0cccccccc0ccc30cc00fc30cccc600",
    "d8fcc0ccccfcc07ccc30fc00cc30fcc0600",
    "d8fcc0ccccfcc07ccc30fc00cc30fcc0600",
    "ccc0c0cc78c0c0cccc30c000cc30c0c0603",
    "ccc0c0cc78c0c0cccc30c000cc30c0c0603",
    "cc7878783078c07cf8187800cc1878c0383",
    "cc7878783078c07cf8187800cc1878c0383",
)
# Each group requires all of its templates so parody boxes carrying only
# "Guru Meditation #" on line 2 (e.g. 329777) are rejected.
GURU_TEMPLATES = (
    ((SOFTWARE_FAILURE_BOX, SOFTWARE_FAILURE_MASK),),
    ((SOFTWARE_FAILURE_KS1_BOX, SOFTWARE_FAILURE_KS1_MASK), (GURU_BOX, GURU_MASK)),
    ((RECOVERABLE_ALERT_BOX, RECOVERABLE_ALERT_MASK), (GURU_BOX, GURU_MASK)),
    ((SOFTWARE_FAILURE_WIDE_BOX, SOFTWARE_FAILURE_WIDE_MASK), (GURU_WIDE_BOX, GURU_WIDE_MASK)),
)
AMBER_ALERT_TEMPLATES = (
    ((RECOVERABLE_ALERT_KS2_BOX, RECOVERABLE_ALERT_KS2_MASK),),
)

# Kickstart 1.x's other alert above a screen, for a task that crashed: its
# first line, "Software error - task held".
HELD_ALERT_BOX = (88, 48, 304, 62)
HELD_ALERT_MASK = tuple(int(row, 16) for row in (
    "07800381000000000000000000000000000100001c001c000701c0",
    "07800381000000000000000000000000000100001c001c000701c0",
    "0cc006c3000000000000000000000000000300000c000c000300c0",
    "0cc006c3000000000000000000000000000300000c000c000300c0",
    "0e078607cc679d8780079d9d879d80000007c787ccc00d878306c0",
    "0e078607cc679d8780079d9d879d80000007c787ccc00d878306c0",
    "070ccf030d60ceccc00ccececccec00fc00300cc0d800eccc30dc0",
    "070ccf030d60ceccc00ccececccec00fc00300cc0d800eccc30dc0",
    "01ccc6030d63cccfc00fccccccccc000000303c78f000ccfc30cc0",
    "01ccc6030d63cccfc00fccccccccc000000303c78f000ccfc30cc0",
    "0cccc60346cccc0c000c0c0c0ccc000000034cc0cd800ccc030cc0",
    "0cccc60346cccc0c000c0c0c0ccc000000034cc0cd800ccc030cc0",
    "07878f0186c77e0780079e1e079e00000001876f9cc01cc7878760",
    "07878f0186c77e0780079e1e079e00000001876f9cc01cc7878760",
))

HELD_BOX = (90, 66, 384, 134)  # x0, y0, x1, y1 around the requester's text
HELD_MATCH = 0.8               # share of the template's ink the screen must reproduce
HELD_INK = 400                 # luminance (3r+6g+b) distance from the box's background
# One row per line of the box, one bit per pixel, 1 = ink ("Software error -
# task held / Finish ALL disk activity / Select CANCEL to reset/debug" and
# the Retry and Cancel gadgets).
HELD_MASK = tuple(int(row, 16) for row in (
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "003e0001e0200000000000000000000000000000000002000000e0000e00003803800001bf",
    "003e0001e0200000000000000000000000000000000002000000e0000e00003803800001bf",
    "006300033060000000000000000000000000000000000600000060000600001801800001bf",
    "006300033060000000000000000000000000000000000600000060000600001801800001bf",
    "00700f8300f8c31f0ee0f8000f8ee3b83e3b800000000f87c0fc630006e0f8181d800001bf",
    "00700f8300f8c31f0ee0f8000f8ee3b83e3b800000000f87c0fc630006e0f8181d800001bf",
    "001c18c78060db0187318c0018c731cc631cc003fc0006006180660007318c1833800001bf",
    "001c18c78060db0187318c0018c731cc631cc003fc0006006180660007318c1833800001bf",
    "000718c30060db0f8631fc001fc6318c6318c00000000603e0f87c000631fc1831800001bf",
    "000718c30060db0f8631fc001fc6318c6318c00000000603e0f87c000631fc1831800001bf",
    "006318c3006466318601800018060180631800000000064c600c66000631801831800001bf",
    "006318c3006466318601800018060180631800000000064c600c66000631801831800001bf",
    "003e0f878038661ecf00f8000f8f03c03e3c000000000387b1f8e3000e30f83c1ec00001bf",
    "003e0f878038661ecf00f8000f8f03c03e3c000000000387b1f8e3000e30f83c1ec00001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "00003fc1800018000e0000183e0f80000e06000380000000002018000180200000000001bf",
    "00003fc1800018000e0000183e0f80000e06000380000000002018000180200000000001bf",
    "000018c0000000000600003c180600000600000180000000006000000000600000000001bf",
    "000018c0000000000600003c180600000600000180000000006000000000600000000001bf",
    "0000180381f8380fc6e0003c18060000760e03f18c001f03e0f83830c380f8c300000001bf",
    "0000180381f8380fc6e0003c18060000760e03f18c001f03e0f83830c380f8c300000001bf",
    "00001f01818c18180730006618060000ce0606019800018630601830c18060c300000001bf",
    "00001f01818c18180730006618060000ce0606019800018630601830c18060c300000001bf",
    "00001801818c180f8630007e18461000c60603e1f0000f86006018198180606600000001bf",
    "00001801818c180f8630007e18461000c60603e1f0000f86006018198180606600000001bf",
    "00001801818c1800c63000c318c63000c6060031980031863064180f0180643c00000001bf",
    "00001801818c1800c63000c318c63000c6060031980031863064180f0180643c00000001bf",
    "00003e03c18c3c1f8e3000c33fcff0007b0f07e38c001ec3e0383c0603c0381800000001bf",
    "00003e03c18c3c1f8e3000c33fcff0007b0f07e38c001ec3e0383c0603c0381800000001bf",
    "000000000000000000000000000000000000000000000000000000000000007000000001bf",
    "000000000000000000000000000000000000000000000000000000000000007000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "003e0003800000020000f81830c3e3fcf800008000000000000000020030380038000001bf",
    "003e0003800000020000f81830c3e3fcf800008000000000000000020030380038000001bf",
    "006300018000000600018c3c38c6318c6000018000000000000000060060180018000001bf",
    "006300018000000600018c3c38c6318c6000018000000000000000060060180018000001bf",
    "00700f8180f83e0f8003003c3ccc0180600003e0f8003b83e0fc3e0f80c1d83e1b8c61edbf",
    "00700f8180f83e0f8003003c3ccc0180600003e0f8003b83e0fc3e0f80c1d83e1b8c61edbf",
    "001c18c1818c63060003006636cc01f0600001818c001cc631806306018338631ccc6319bf",
    "001c18c1818c63060003006636cc01f0600001818c001cc631806306018338631ccc6319bf",
    "00071fc181fc60060003007e33cc0180610001818c0018c7f0f87f060303187f18cc6319bf",
    "00071fc181fc60060003007e33cc0180610001818c0018c7f0f87f060303187f18cc6319bf",
    "006318018180630640018cc331c6318c630001918c001806000c60064603186018cc61f1bf",
    "006318018180630640018cc331c6318c630001918c001806000c60064603186018cc61f1bf",
    "003e0f83c0f83e038000f8c330c3e3fcff0000e0f8003c03e1f83e038c01ec3e0f87b019bf",
    "003e0f83c0f83e038000f8c330c3e3fcff0000e0f8003c03e1f83e038c01ec3e0f87b019bf",
    "0000000000000000000000000000000000000000000000000000000000000000000003f1bf",
    "0000000000000000000000000000000000000000000000000000000000000000000003f1bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
    "000000000000000000000000000000000000000000000000000000000000000000000001bf",
))


# Kickstart 2.x/3.x Intuition requester titles at top-left, cropped past the
# default mouse pointer ("ftware Failure" and "stem Request") in bare-ROM
# Topaz 9 and Workbench Topaz 8 fonts.
SOFTWARE_FAILURE_REQ_BOX = (102, 40, 238, 54)
SOFTWARE_FAILURE_REQ_MASK = _mask(
    "3c1800000000000007f0000c0600000000",
    "3c1800000000000007f0000c0600000000",
    "6018000000000000060000000600000000",
    "6018000000000000060000000600000000",
    "f83f1863e1f83e000600f80c060631f83e",
    "f83f1863e1f83e000600f80c060631f83e",
    "60181860318c630007c00c0c0606318c63",
    "60181860318c630007c00c0c0606318c63",
    "60181b63f1807f000600fc0c060631807f",
    "60181b63f1807f000600fc0c060631807f",
    "60180fc63180600006018c0c0606318060",
    "60180fc63180600006018c0c0606318060",
    "600f0cc3f1803e000600fc060303f1803e",
    "600f0cc3f1803e000600fc060303f1803e",
)
SOFTWARE_FAILURE_REQ_WB_BOX = (97, 40, 207, 54)
SOFTWARE_FAILURE_REQ_WB_MASK = _mask(
    "0e1800000000003f000c0c000000",
    "0e1800000000003f000c0c000000",
    "181800000000003000000c000000",
    "181800000000003000000c000000",
    "3e3e631e3e1e00301e0c0c333e1e",
    "3e3e631e3e1e00301e0c0c333e1e",
    "181863033333003c030c0c333333",
    "181863033333003c030c0c333333",
    "18186b1f303f00301f0c0c33303f",
    "18186b1f303f00301f0c0c33303f",
    "18187f3330300030330c0c333030",
    "18187f3330300030330c0c333030",
    "180e361f301e00301f06061f301e",
    "180e361f301e00301f06061f301e",
)
TASK_HELD_REQUESTERS = (
    (HELD_BOX, HELD_MASK),
    (SOFTWARE_FAILURE_REQ_BOX, SOFTWARE_FAILURE_REQ_MASK),
    (SOFTWARE_FAILURE_REQ_WB_BOX, SOFTWARE_FAILURE_REQ_WB_MASK),
)

SYSTEM_REQUEST_BOX = (101, 40, 218, 56)
SYSTEM_REQUEST_MASK = _mask(
    "00018000000007e000000000000018",
    "00018000000007e000000000000018",
    "000180000000063000000000000018",
    "000180000000063000000000000018",
    "0f83f0f873000630f83f18c3e0f83f",
    "0f83f0f873000630f83f18c3e0f83f",
    "1801818c7f8007e18c6318c6318018",
    "1801818c7f8007e18c6318c6318018",
    "0f8181fc6d800661fc6318c7f0f818",
    "0f8181fc6d800661fc6318c7f0f818",
    "00c1818061800631803f18c6000c18",
    "00c1818061800631803f18c6000c18",
    "1f80f0f861800630f8030fc3e1f80f",
    "1f80f0f861800630f8030fc3e1f80f",
    "000000000000000000030000000000",
    "000000000000000000030000000000",
)
SYSTEM_REQUEST_WB_BOX = (97, 40, 190, 56)
SYSTEM_REQUEST_WB_MASK = _mask(
    "000c0000001f00000000000c",
    "000c0000001f00000000000c",
    "000c0000001980000000000c",
    "000c0000001980000000000c",
    "0f1f0f3b00198f0f998f0f1f",
    "0f1f0f3b00198f0f998f0f1f",
    "180c19bf801f19999999980c",
    "180c19bf801f19999999980c",
    "0f0c1fb5801b1f99999f8f0c",
    "0f0c1fb5801b1f99999f8f0c",
    "018c18318019980f9998018c",
    "018c18318019980f9998018c",
    "1f070f3180198f018f8f1f07",
    "1f070f3180198f018f8f1f07",
    "000000000000000180000000",
    "000000000000000180000000",
)
SYSTEM_REQUEST_TEMPLATES = (
    (SYSTEM_REQUEST_BOX, SYSTEM_REQUEST_MASK),
    (SYSTEM_REQUEST_WB_BOX, SYSTEM_REQUEST_WB_MASK),
)


# Kickstart 2.x/3.x animated Insert-Floppy boot screen: static purple (#441144)
# top band and "Commodore-Amiga, Inc." in peach (#EEAA88). Identical across
# KS 2.04, 3.0, and 3.1 (captured black-box from Amiberry).
KS_BOOT_BG = (68, 17, 68)
KS_BOOT_INK = (238, 170, 136)
_KS_BOOT_BAND_X = (20, 730)
_KS_BOOT_BAND_YS = (20, 130)
_KS_BOOT_BG_ROW = bytes(KS_BOOT_BG) * (_KS_BOOT_BAND_X[1] - _KS_BOOT_BAND_X[0])
INSERT_FLOPPY_BOX = (117, 384, 322, 400)
INSERT_FLOPPY_MAX_ROWS = 400
INSERT_FLOPPY_MASK = tuple(int(row, 16) for row in (
    "07c00000000000300000000000f80003000000000001e0000000",
    "07c00000000000300000000000f80003000000000001e0000000",
    "0c0000000000003000000000018c0000000000000000c0000000",
    "0c0000000000003000000000018c0000000000000000c0000000",
    "1803e1cc730f83f0f87e0f80018c730303f0f8000000c1f81f00",
    "1803e1cc730f83f0f87e0f80018c730303f0f8000000c1f81f00",
    "180631fe7f98c6318c6318c7f9fc7f8306300c000000c18c3000",
    "180631fe7f98c6318c6318c7f9fc7f8306300c000000c18c3000",
    "180631b66d98c6318c601fc0018c6d830630fc000000c18c3000",
    "180631b66d98c6318c601fc0018c6d830630fc000000c18c3000",
    "0c0631866198c6318c601800018c618303f18c0c0000c18c3003",
    "0c0631866198c6318c601800018c618303f18c0c0000c18c3003",
    "07c3e186618f83f0f8600f80018c61818030fc0c0001e18c1f03",
    "07c3e186618f83f0f8600f80018c61818030fc0c0001e18c1f03",
    "0000000000000000000000000000000003e00018000000000000",
    "0000000000000000000000000000000003e00018000000000000",
))


def _lum(pixel):
    return 3 * pixel[0] + 6 * pixel[1] + pixel[2]


def _alert_red(r, g, b):
    return r > 150 and g < 90 and b < 60


def _alert_amber(r, g, b):
    return r > 150 and 90 <= g <= 210 and b < 80


def _crop(rows, area):
    """The pixels of ``area`` (x0, y0, x1, y1), a list per row; None when
    the screen is too small to hold it."""
    x0, y0, x1, y1 = area
    if len(rows) < y1 or len(rows[0]) < 3 * x1:
        return None
    return [[tuple(row[3 * x:3 * x + 3]) for x in range(x0, x1)]
            for row in rows[y0:y1]]


def _reads(crop, mask, ink, match):
    """True when the ink of ``crop`` is the template ``mask``'s: ``ink(px)``
    says which of its pixels are."""
    both = either = 0
    for pixels, want in zip(crop, mask):
        bits = 0
        for px in pixels:
            bits = bits << 1 | ink(px)
        both += (bits & want).bit_count()
        either += (bits | want).bit_count()
    return both >= match * either


def _reads_requester(rows, area, mask):
    """Palette-independent template match: commonest colour in ``area`` is the
    background and pixels differing in luminance beyond HELD_INK are ink."""
    crop = _crop(rows, area)
    if not crop:
        return False
    background = _lum(collections.Counter(
        itertools.chain.from_iterable(crop)).most_common(1)[0][0])
    return _reads(crop, mask,
                  lambda px: abs(_lum(px) - background) > HELD_INK, HELD_MATCH)


def _task_held(rows):
    return (any(_reads_requester(rows, area, mask)
                for area, mask in TASK_HELD_REQUESTERS)
            or _says(rows, HELD_ALERT_BOX, HELD_ALERT_MASK))


def _system_request(rows):
    return any(_reads_requester(rows, area, mask)
               for area, mask in SYSTEM_REQUEST_TEMPLATES)


def _says(rows, area, mask, ink=_alert_red):
    """True when an alert's words, the template ``mask``, are in ``area``."""
    crop = _crop(rows, area)
    return bool(crop) and _reads(crop, mask, lambda px: ink(*px), ALERT_MATCH)


def _says_group(rows, templates, ink):
    return any(all(_says(rows, area, mask, ink) for area, mask in group)
               for group in templates)


def _says_guru(rows):
    """Recognize exec's red and amber alert headers, independent of the
    border blink, the background colour, and the screen underneath."""
    return (_says_group(rows, GURU_TEMPLATES, _alert_red)
            or _says_group(rows, AMBER_ALERT_TEMPLATES, _alert_amber))


def _has_ks_boot_bg(rows):
    x0, x1 = _KS_BOOT_BAND_X
    if len(rows) <= max(_KS_BOOT_BAND_YS) or len(rows[0]) < 3 * x1:
        return False
    return all(rows[y][3 * x0:3 * x1] == _KS_BOOT_BG_ROW
               for y in _KS_BOOT_BAND_YS)


def _says_insert_floppy(png):
    try:
        decoded = _rows(png, max_rows=INSERT_FLOPPY_MAX_ROWS)
        next(decoded)
        rows = list(decoded)
    except (ValueError, zlib.error, struct.error, StopIteration):
        return False
    crop = _crop(rows, INSERT_FLOPPY_BOX)
    return bool(crop) and _reads(
        crop, INSERT_FLOPPY_MASK, lambda px: px == KS_BOOT_INK, ALERT_MATCH)


ALERT_MAX_ROWS = 140  # all alert boxes sit within y < 134


def box(png):
    """Which system screen the screenshot shows: "guru", "task-held",
    "system-request", "insert-floppy", or "" for none."""
    try:
        decoded = _rows(png, max_rows=ALERT_MAX_ROWS)
        next(decoded)  # height; matching uses the decoded rows
        rows = list(decoded)
    except (ValueError, zlib.error, struct.error, StopIteration):
        return ""
    if _says_guru(rows):
        return "guru"
    if _task_held(rows):
        return "task-held"
    if _system_request(rows):
        return "system-request"
    if _has_ks_boot_bg(rows) and _says_insert_floppy(png):
        return "insert-floppy"
    return ""
