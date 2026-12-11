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

As a superuser, open **Settings → Books**, choose an empty book, and select the GnuCash
file and the author in **GnuCash import**. **Import** writes the operations immediately.
Plain or gzipped GnuCash XML is supported. Import preserves the currencies and their
amounts without rounding. Currency exchanges and splits across several categories are not supported.

[Contributing](https://github.com/idlesign/deneg/blob/HEAD/CONTRIBUTING.md)
