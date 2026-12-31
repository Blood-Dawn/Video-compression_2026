# Desktop layout

Written 2026-12-30 with the layout change. It records what was looked at, what
changed and why.

## What was wrong

SVCS runs in its own window now, but it still looked like a web page: a header
row, a second row of upper case tabs under it, and round buttons with a single
symbol that only a tooltip explained. The idle pill said OFFLINE although the
app was running.

## What the guidance says

Microsoft's Windows app design docs (source repository
[MicrosoftDocs/windows-dev-docs](https://github.com/MicrosoftDocs/windows-dev-docs)):

- [NavigationView](https://learn.microsoft.com/windows/apps/design/controls/navigationview):
  use a left pane for 5 to 10 top level sections of equal weight. It is fully
  open from 1008 px wide and shrinks to icons below that. SVCS has 9 sections,
  10 with Dev.
- [Navigation basics](https://learn.microsoft.com/windows/apps/design/basics/navigation-basics):
  keep destinations in the usual places and label them clearly.
- [Writing style](https://learn.microsoft.com/windows/apps/design/style/writing-style):
  capitalize the start of each label, not every letter.

For video software, the [SINTEF CCTV human factors guideline](https://www.sintef.no/globalassets/project/hfc/documents/cctv-hf-guidelines-revision-1-3-may2015.pdf)
(2015) starts from the operator's tasks. That is why the sections are grouped by
what a person is doing.

## What changed

- Sections moved to a left pane with an icon and a name each, in four groups:
  Home and Library; Auto compress and Security cam; Metrics, Deep search and
  Search; Tools and Encrypt.
- One header row. Theme, Activity, Feedback and Help show their names from
  1200 px wide.
- The idle pill says IDLE.
- The scanline overlay that dimmed every screen is gone.
- The window reopens at its last size and position, maximized if it was.
- The Windows title bar follows the light or dark choice.
- Advanced view uses three columns from 1600 px (was 1400), because the pane
  takes 208 px.

Phones (720 px and narrower) keep the bottom bar. The existing shortcuts
(Ctrl+K for commands, Alt+1 to Alt+9 for sections) are unchanged.
