# TradeFlow design system - Phase 3

The product identity is **TradeFlow** with subtitle **Trade Operations Platform**. No client logo is used. A text mark is configurable as an eventual organization brand location; no organization logo upload exists in Phase 3.

| Token or control | Implementation | Use |
|---|---|---|
| Navy sidebar | `--sidebar: #10233d` in light mode | Navigation and stable hierarchy |
| Blue action | `--blue`, primary button `#236abf` | Interactive actions and links |
| Surface and border | `--surface`, `--border` | Cards, fields, tables, dialogs |
| Muted text | `--muted` (`#586a80` light, `#9bb0c8` dark) | Secondary labels; refined after axe contrast measurement |
| Spacing | 8-35px recurring increments | Dense but readable administrative layout |
| Typography | System sans stack, 10-28px scale | No external font request |
| Status | `Badge` active/inactive | Catalog and user state. Light tokens `#0f5f43`/`#e4f6ed` and `#3f4c5c`/`#e6ebf1`; dark tokens `#8ee0b8`/`#12352a` and `#c7d6e6`/`#2c3d54`. Measured 4.99:1 to 8.61:1 after an axe finding on the inactive badge |
| Data | `Table`, `Pagination`, search/filter/sort toolbar | Deliberate internal horizontal table scroll |
| Interaction | `Form`, `Input`, `Select`, `Modal`, `ErrorView`, `Loading` | Reused across supported entities |

Light/dark themes use CSS custom properties and a local preference; theme switching does not affect authentication state. Focus-visible uses a blue 3px outline. Buttons and inputs use semantic native elements with labels. Dialogs expose `role=dialog`, `aria-modal`, accessible names and Escape close. The dialog currently lacks a complete focus trap and automated screen-reader review; these are recorded accessibility limitations. Reduced-motion preference removes transitions.

At 1100px, dashboard and currency grids stack. At 800px, sidebar becomes a drawer. At 540px, forms and metrics compress to one/two columns. Six target viewports were checked by Playwright for horizontal page overflow and working mobile navigation; complex tables scroll inside their cards. Axe reported no serious or critical findings on all six sampled states after the contrast corrections described in `docs/specifications/FRONTEND_ACCESSIBILITY.md`. This does not claim WCAG certification.
