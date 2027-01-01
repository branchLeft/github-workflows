# github-workflows

Reusable GitHub Actions workflows and actions shared by branchLeft's repositories, including those behind PublicPress, its platform for independent journalism. A check or a delivery step is written once here, and each repository calls it at a fixed version.

[The shared workflows](docs/workflows.md) says how to call them.

## Run and test

The tools and actions are Python and shell, and need PyYAML.

```sh
python3 -m venv .venv && . .venv/bin/activate
pip install --require-hashes --no-deps -r tools/lint-requirements.txt
pip install pyyaml
for suite in .github/actions/*/; do python3 -m unittest discover -s "$suite" -p 'test_*.py'; done
python3 -m unittest discover -s tools -p 'test_*.py'
./tools/docs-lint.test.sh
./tools/opv-lint.test.sh
```

[lint-self.yml](.github/workflows/lint-self.yml) holds the lint and type-check commands CI runs.

## Contributing

See [the contribution guide](https://github.com/branchLeft/.github/blob/main/CONTRIBUTING.md). Report a security problem privately, as the [security policy](https://github.com/branchLeft/.github/blob/main/SECURITY.md) describes; do not open a public issue.

[MIT](LICENSE).
