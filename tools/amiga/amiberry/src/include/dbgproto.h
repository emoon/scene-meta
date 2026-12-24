/*
* Local patch: headless batch debug protocol (--dbg), used by the Demokick
* test harness (tools/runner.py). See ../../SNAPSHOT.md and the repo's
* protocol design (vamiga_demo_rom issue #77).
*
* Commands arrive as repeated `--dbg "<cmd>"` argv entries and execute in
* order; each emits one NDJSON line on stdout:
*   {"seq":N,"cmd":"<verbatim>","result":{...}}
* A CPU halt mid-batch emits {"event":"halt",...} and exits non-zero.
*/

#ifndef UAE_DBGPROTO_H
#define UAE_DBGPROTO_H

#include "uae/types.h"

/* Non-zero once at least one --dbg command was collected. */
extern int dbgproto_active;
/* Fast gate for the per-instruction CPU-loop hook (initial dispatch +
 * breakpoint scan). Checked inline in the m68k run loops. */
extern int dbgproto_instr_gate;
/* Exit code for the process; set to 2 by a halt event. */
extern int dbgproto_exit_code;
/* --warp-until-audio-dma: warp from reset until audio DMA first becomes
 * effective (interactive fast-forward through boot/decrunch to the music).
 * One-shot: cleared by the DMACON hook when it releases warp. Independent
 * of dbgproto_active — usable without any --dbg command. */
extern int dbgproto_warp_until_audio;

/* Non-zero pointer while ROM PC coverage tracking (`romcov on`) is active.
 * Points to a 32 KB bitmap covering $F80000..$FFFFFF (2-byte aligned, 1 bit
 * per word). Independent of dbgproto_instr_gate so JIT stays enabled. */
extern uae_u8 *dbgproto_romcov_bits;
static inline void dbgproto_note_romcov(uaecptr pc)
{
	uae_u8 *b = dbgproto_romcov_bits;
	if (b) {
		uae_u32 rel = pc - 0x00f80000u;
		if (rel < 0x00080000u) {
			uae_u32 bit = rel >> 1;
			b[bit >> 3] |= (uae_u8)(1u << (bit & 7));
		}
	}
}

void dbgproto_add_command(const char *cmd);   /* from --dbg argv parsing */
void dbgproto_instr(uaecptr pc);              /* per instruction when gated */
void dbgproto_vsync(void);                    /* once per emulated frame */
void dbgproto_audio_dma(void);                /* audio DMA channel enabled */
void dbgproto_halt(int id);                   /* from cpu_halt() */
void dbgproto_exception(int nr, uaecptr pc, uaecptr vecpc, int sv); /* from Exception_normal() */
void dbgproto_note_audio_reg(int nr, int reg, unsigned v);
void dbgproto_note_audio_loop(int nr);
void dbgproto_note_audio_sample(int nr, int sample, int vol);
extern int dbgproto_read_trace;
void dbgproto_note_read(uaecptr addr, int size);
void dbgproto_note_cpu_reset(void);           /* from cpureset(), the RESET op */

/* Swap-wait detector notes, called from disk.cpp (cheap counters; the
 * heuristic itself runs in dbgproto_vsync). A demo waiting for a disk swap
 * polls CIA-A PRA /CHNG with a drive selected while disk DMA is idle —
 * see docs/demo-tricks.md ("disk-swap sample sweep") in the repo root. */
void dbgproto_note_chng_poll(uae_u32 pc);     /* PRA read, >=1 drive selected */
void dbgproto_note_disk_step(void);           /* head step pulse */
void dbgproto_note_disk_dma(int cyl);         /* disk DMA started; cyl = highest
                                                 selected-drive cylinder, -1 if
                                                 none selected */

/* `display measure`: non-zero while on. custom.cpp then notes every line
 * that showed bitplanes: its columns x0 to x1 (not included), in lores
 * pixels as DIWSTRT counts them, its resolution (0 lores, 1 hires, 2
 * super-hires), whether it was interlaced, and COP1LC. */
extern int dbgproto_display_on;
void dbgproto_display_line(int line, int x0, int x1, int res, bool lace,
	uae_u32 cop1lc, uae_u16 diwstrt, uae_u16 diwstop);

/* Implemented in custom.cpp (needs its file-static chipset state). */
struct dbgproto_custom_state {
	uae_u16 dmacon, intena, intreq, bplcon0;
	int ddfstrt, ddfstop, diwstrt, diwstop;
	uae_u32 coppc, cop1lc, cop2lc;
	int vpos;
	int bpl_active;
};
void dbgproto_custom_status(struct dbgproto_custom_state *out);

#endif /* UAE_DBGPROTO_H */
