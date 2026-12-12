# 10 — Accessibility

Target: **WCAG 2.2 level AA** for the tester-facing pages, and the same baseline for the admin pages.

## What is built in
| Need | How the portal meets it |
|---|---|
| Keyboard only | Every action is a real link, button or form control. A "Skip to main content" link is the first stop. Focus is always visible (3px ring, high contrast in light and dark). No keyboard traps, no hover-only controls. |
| Screen readers | One `h1` per page, landmarks (`header`, `nav`, `main`, `footer`), labelled navigation with `aria-current`, unique page titles (prefixed `Error:` when a form fails). Fields have visible labels, hints and errors wired with `aria-describedby` / `aria-invalid`. |
| Errors | A summary at the top is announced (`role="alert"`), receives focus, and links to each field. Each field repeats its message next to the input, in text, never by colour alone. Messages say how to fix the problem. |
| Low vision | Text contrast of at least 4.5:1 in both themes, 17px base size, layout reflows down to 320px with no sideways scrolling, works at 200% zoom, honours dark mode and Windows High Contrast (`forced-colors`). |
| Motor | Targets are at least 44×44px. Nothing depends on dragging, timing or precise gestures. |
| Cognitive | One task per page, plain language, WhatsApp shown first with email as a clearly labelled alternative, the optional note is collapsed, the single-app choice is skipped. |
| Sign-in without memory tests | No passwords and no puzzles: a 6-digit code that can be pasted or auto-filled (`autocomplete="one-time-code"`), with the correct mobile keyboards (`tel`, `email`, numeric). The page says how long the code lasts (10 minutes), and a new one can be requested. |
| Motion | Minimal transitions, removed under `prefers-reduced-motion`. |
| No JavaScript | Everything works without it; the script only moves focus to errors and adds polite, debounced hints. |

## How it was checked
- Automated: axe-core (WCAG 2.0/2.1/2.2 A and AA plus best-practice rules) on every page and state, in light, dark and mobile layouts: 0 violations.
- Scripted: keyboard-only request flow, focus lands on the error summary after a failed submit, no overflow at 320px, no target under 24px.

## What still needs people
Automated tools find only part of the problems. Before a wider launch, do one pass each with NVDA or JAWS (Windows), VoiceOver (iOS) and TalkBack (Android), and ask at least one tester who uses assistive technology daily.

- Cloudflare Turnstile is a third-party widget; it is designed to be accessible and usually needs no interaction, but test it with your settings.
- The WhatsApp and email message texts are plain language; keep them that way when you edit templates in Meta Business Manager.
- Each beta app is responsible for its own accessibility; the portal only covers the gate.
