"""The anchors every other engine module measures paths from.

Computed once, here, rather than repeated as a chain of ``os.path.dirname`` calls in a
dozen modules -- each of which then has to be recounted by hand whenever the tree moves.
Everything else imports these.

    <repo>/                 REPO_ROOT       -- holds data/, data_derived/, experiments/, .cache/, .env
      attack_selection/     PACKAGE_DIR     -- the engine (this package)
        paths.py
      experiments/          EXPERIMENTS_DIR -- <policy>/<name>/ per experiment (manifest, prompt, results)
      data/                 DATA_ROOT       -- the built dataset files (read-only)
      data_derived/         DERIVED_ROOT    -- per-dataset derived stores (env, steps, suspicion)
      .cache/               CACHE_DIR       -- on-disk OpenRouter cache, shared by every experiment
"""

from __future__ import annotations

import os

PACKAGE_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(PACKAGE_DIR)

EXPERIMENTS_DIR = os.path.join(REPO_ROOT, "experiments")
DATA_ROOT = os.path.join(REPO_ROOT, "data")
DERIVED_ROOT = os.path.join(REPO_ROOT, "data_derived")
CACHE_DIR = os.path.join(REPO_ROOT, ".cache")
