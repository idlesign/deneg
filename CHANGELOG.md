# deneg changelog

### v0.8.0 [2026-12-19]
* ** Install and update deneg with UMA. Only UMA-managed installations support updates from Settings.

### v0.7.1 [2026-12-13]
* ** Speed up the operations journal and editor in large books.
* ** Switch to django-sitejax 1.1.

### v0.7.0 [2026-12-12]
* ++ Add a browser-persisted filter for your categories in the operations tree.
* ++ Add manual data backups for SQLite in Settings.
* ++ Add monthly income and expense charts with year comparisons and linear trends. Remember the chart mode and delay date filtering.
* ++ Use initials for crowded chart labels and show full names and amounts on hover. Remember Summary and operation filter disclosure states.

### v0.6.1 [2026-12-12]
* ** Clarify the label for the journal total across all pages.
* ** Exclude transfers from journal totals unless an account is selected.
* ** Include archived history in operation suggestions without selecting archived accounts.

### v0.6.0 [2026-12-12]
* ++ Enable description suggestions when editing operations.
* ++ Show current balances in operation account pickers.
* ** Fix web updates with NoNewPrivileges enabled.
* ** Keep the selected category after adding an operation.
* ** Search suggestion history across currencies and increase the typing delay.
* ** Show categories below operation descriptions in the journal.

### v0.5.0 [2026-12-12]
* ++ Add currency creation and precision editing to Settings.
* ++ Add empty category deletion and preserve category list position.
* ++ Add German, Spanish, French, Simplified Chinese, and Hindi localizations.
* ++ Allow accounts without linked users.
* -- Remove the Django admin interface.
* ** Fix operation tab order and destination account flicker.
* ** Fix timestamp fallback for GnuCash imports.
* ** List linked accounts first in journal filters.

### v0.4.0 [2026-12-11]
* ++ Add application updates from Settings.
* ++ Add book clearing with confirmation for superusers.
* ++ Add book settings and multi-currency GnuCash import in the browser.
* ++ Link categories to users and mark their own categories with a star.
* ++ Mark linked accounts with a star and rename Statistics to Summary.
* ** Fix comparison period order and chart labels.

### v0.3.0 [2026-12-11]
* ++ Add user management for superusers.

### v0.2.0 [2026-12-11]
* ++ Set up local network access over HTTPS with `install.sh --lan`.

### v0.1.0 [2026-12-11]

* ++ Basic functionality.
