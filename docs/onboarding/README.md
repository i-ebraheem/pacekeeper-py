# Newcomer guide

`index.html` explains this project line by line, for someone who has never seen
it. It is one file and works offline.

**To read it:** clone the repository and open `docs/onboarding/index.html` in a
browser. GitHub shows only its source.

## After you change code

`index.html` is generated, so do not edit it. Edit the notes and rebuild:

```sh
uv run python docs/onboarding/build.py            # build; stops if explained code changed
uv run python docs/onboarding/build.py --accept   # you reread the notes and they are true: record that, build
uv run python docs/onboarding/build.py --check    # check everything, write nothing
```

1. Run the build. It lists the files that changed since their notes were read.
2. Reread those notes next to the new code. Also check `chapters.html`: its
   diagrams, labs and word list describe the code too.
3. Fix what is no longer true, then run with `--accept`.
4. Open the page and look at what you changed.
5. Commit the notes, `accepted.json` and `index.html` with the code.

The build proves that every file has notes and every note finds its line. It
cannot tell whether a note is true. CI does not run it.

## Files

| File            | What it is                                                         |
| --------------- | ------------------------------------------------------------------ |
| `route.json`    | The reading order, and the files left out on purpose               |
| `chapters.html` | The warm-up chapters: diagrams, playground text, labs, word list   |
| `notes/*.md`    | The explanations, file by file                                     |
| `accepted.json` | Fingerprints of the code the notes were last checked against       |
| `shell/`        | The page itself: template, style, script and fonts                 |
| `build.py`      | The generator. It needs only Python                                |

A new source file must be added to `route.json` and given notes, or skipped there.

`shell/` is the same in the JavaScript and Python repositories. Change both.

## Writing notes

```text
=== src/pacekeeper/_window.py
title: A short title
summary: One or two sentences about the whole file.

@ start of a line in the file
# Title of this block
What these lines do.
why: Why it is done this way.
watch: What is easy to break here.
learn: A language feature a newcomer may not know.
> part of a line :: A remark shown under that line.

? A question
* The right answer
- A wrong answer
because: Why the right answer is right.
```

- `@` starts a block at the next line that begins with that text. The first
  block must start at line 1. A block has at most 45 lines that are not blank.
- `tests: auto` after the summary makes one block per test and uses the test
  names as the explanation.
- Write plain English and short sentences. No secrets, customer data or private
  notes: this repository is public.

## Fonts

Barlow and JetBrains Mono, both under the SIL Open Font License. The licence
texts are in `shell/fonts/`.
