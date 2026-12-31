# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2026 Arafat Zahan (@kuasha420)
# Corporate Stewardship & Infrastructure: Purrfect Software Limited (PSL)
# Governed by: ICARO-42/b Ordinance (Company-Supported Personal IP Framework)

"""Module entry point for ``python3 -m pipeline.microblog``."""

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
