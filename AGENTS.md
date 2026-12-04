# Agent Guidelines (`demoscene-metadata`)

## Verification

Run the full unit test suite before committing:

```bash
cd tools && python3 -m unittest discover -s tests -t .
```

## CodeScene Code Health Workflow

- Run CodeScene `code_health_review` on any source file you modify.
- If a file's Code Health score drops or new code smells are introduced, refactor to fix them and verify with `code_health_score`.
- Run `pre_commit_code_health_safeguard` on the repository before finishing or committing.

## Clean-Room Rule

Never disassemble, hexdump, or byte-compare any Kickstart ROM image (`kick*.rom`, `roms/*`). Use black-box emulator observation and published AmigaOS ABIs only.
