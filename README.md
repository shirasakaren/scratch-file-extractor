# Scratch File Extractor

Extracts Scratch projects and sprites into organized folders.

Requires Python 3. No extra packages needed.

## Usage

Download the script and run it:

```bash
curl -O https://raw.githubusercontent.com/shirasakaren/scratch-file-extractor/main/scratch_extractor.py
python3 scratch_extractor.py PATH_TO_FILE
```

Example:

```bash
python3 scratch_extractor.py my_game.sb3
```

This creates a folder named after the project containing `project.json`, the stage, one folder per sprite, and readable `scripts/`, `costumes/` and `sounds/` folders inside each one.

## Supported files

`.sb`, `.sb2`, `.sb3`, `.sbx`, `.sjr`, `.sprite`, `.sprite2`, `.sprite3`

Extract several files or choose an output folder:

```bash
python3 scratch_extractor.py game1.sb3 game2.sb2 --out extracted
```
