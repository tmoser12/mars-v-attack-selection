"""The experiment engine for both policies (start, stop) and both arenas (Bash, Linux).

One engine, configured by each experiment's manifest: ``policy`` picks the evaluation,
``dataset.source`` picks the data, ``unit`` picks the call plan. Experiments live in
``<repo>/experiments/<policy>/``. Run it with ``python -m attack_selection <subcommand>``.
"""
