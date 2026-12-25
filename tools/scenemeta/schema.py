"""The vocabulary of the data files (see docs/DESIGN.md)."""

# Databases a production can be keyed by.
NAMESPACES = ("demozoo", "csdb")

# How an entry was found, least trusted first.
SOURCES = ("script", "ai", "verified")

RESULTS = ("broken", "crashes-later", "unknown", "unsupported")

KINDS = ("collection", "standalone", "separate-disks", "menu", "boot_fresh", "still", "audio")

# What the production is started from, when it is not the first thing its
# download offers.
BOOTS = ("floppy", "hd")

# What a production needs beyond a bare Kickstart ROM: an OS environment
# (workbench) or a library to stage (a name ending in .library).
REQUIRES = ("workbench", "diskfont.library")

# The shape of the area a production draws into, when it is not the
# screen's.
ASPECT_16_9 = "16:9"
ASPECTS = (ASPECT_16_9,)

# Measurements describe playback; they never change how an entry is run.
TIMING_FIELDS = ("start", "end", "ending")
ANNOTATIONS = ("area", "aspect", "runs_best_on", "works_on_demokick") + TIMING_FIELDS
PRESERVED_ANNOTATIONS = TIMING_FIELDS + ("runs_best_on", "works_on_demokick")
ENDINGS = ("exit", "loop", "still", "interactive", "crash")


def bucket(title):
    """The file a production is kept in: the first character of its title."""
    c = title[:1].lower()
    if "a" <= c <= "z":
        return c
    if "0" <= c <= "9":
        return "0-9"
    return "misc"
