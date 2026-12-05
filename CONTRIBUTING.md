# Contributing

Issues and pull requests are welcome. Useful directions: additional risk models (play vs
prospect risk, dependent prospects), economic modules, single sign-on adapters, map view.

1. Fork the repo and create a branch.
2. `pip install -e ".[dev]"`
3. Add tests for new behaviour; run `pytest -q`.
4. Open a pull request describing the problem and the change.

Never commit real prospect data, credentials or `.env` files.
