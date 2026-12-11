# deneg

<https://idlesign.github.io/deneg/>

[![release](https://img.shields.io/pypi/v/deneg.svg)](https://pypi.python.org/pypi/deneg)
[![lic](https://img.shields.io/pypi/l/deneg.svg)](https://pypi.python.org/pypi/deneg)

## Description

A self-hosted web ledger for personal finances.

## Features

- Record income, expenses, transfers and opening balances. Account balances are calculated from the journal.
- Track accounts in different currencies and archive unused accounts without losing their history.
- Organize income and expenses into nested categories.
- Find and edit entries. Filter the journal by description, amount, date range, account or category.
- See income and expenses by category and compare with the same period a month or a year earlier.

## Installation

Requires Python 3.12+. See the [installation guide](https://github.com/idlesign/deneg/blob/HEAD/INSTALL.md)
for systemd and standalone setup.

## Import from GnuCash

Initialize an empty ledger and back up the database. The importer accepts plain or gzipped
GnuCash XML in RUB. Splits across several categories are not supported.

```bash
deneg import_gnucash book.gnucash --user USERNAME
```

Run it from the configuration directory. Check the preview and rerun with `--confirm` to import.

[Contributing](https://github.com/idlesign/deneg/blob/HEAD/CONTRIBUTING.md)
