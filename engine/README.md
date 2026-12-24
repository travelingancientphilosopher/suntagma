# The engine

The build tools every project uses: `scripts/` (export, round trip, bibliography, checks), the `Makefile` with all the
`make` targets, and `style-default/`, the templates, filters and citation styles a new project starts with.

They first came from an edited volume's own tooling. From now on, changes to the tools are made here,
in the app, and every project that has no `scripts/` of its own picks them up at once.

A project's two-line `Makefile` includes this one through `~/.config/volume-editor/engine`, a link the app keeps pointing
here, so `make chapter-pdf CHAPTER=<id>` works from a terminal too. `make` alone lists the targets for the kind of
project it is run in (`type:` in project.yaml): a paper gets short names with no `CHAPTER=` (`make pdf`, `make docx-author`,
`make docx-tracked`; CHAPTER defaults to `paper`), a volume its chapter and whole-volume targets, a facing translation its
facing-* targets. "Include build tools" in the app copies `scripts/` and this
`Makefile` into a project, which then no longer depends on the app.

Raise `VERSION` when a change alters what a build produces.
