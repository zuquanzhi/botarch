# Contributing to BotArch

You can help by trying the first-run flow, improving a translation or sending a focused change. English, Chinese and Japanese reports are welcome.

## Try the project

Run `python3 examples/review.py .` to inspect local onboarding indicators. It reads a bounded portion of the README and checks file names. This command uses the Python standard library and works offline. Add `--out first-run.md` to save the checklist in a new file.

With Go 1.22+, POSIX Python 3.11+ and Docker, run `bash scripts/demo.sh --workspace .`. Inspect the two findings, approve the proposed draft once or decline it, and check the resulting report. After approval a separate bot reads the saved Markdown file and checks its contents. Download it from **Messages & memory** before pressing Enter. See the [runner guide](docs/runner.md) to keep the workspace.

## Report an obstacle

Use the [first-run feedback form](https://github.com/zuquanzhi/botarch/issues/new?template=first-run.yml) and describe what you tried, the first confusing step and what you expected to see. Summarize the smallest failing example. Screenshots are optional. Remove credentials, connection strings, private goals, file paths and personal information. Avoid sharing raw environment dumps.

## Send a change

1. Start from `main`. Focus the change on one user-visible outcome and explain how to reproduce it.
2. Keep the Go HTTP contract compatible. Add a new numbered migration for persistent schema changes. Existing databases must retain decisions and attempt history.
3. Test with local fixtures. Include denial and recovery paths for permissions, leases, delivery and paid work. Never use production accounts or provider keys in CI.
4. Update the three README entry points when the first-run experience changes. Put protocol details in [docs](docs).
5. Link the tests you ran in the pull request and say which environments remain unverified.

### Local checks

Set `BOTARCH_TEST_DATABASE_URL` to a dedicated PostgreSQL test database where the role can create schemas. Database tests skip without it. [Detailed verification](docs/api.md#verification) includes the optional Chrome driver.

```bash
gofmt -l .
go vet ./...
go test -race -count=1 -v ./...
python3 -B -m unittest discover -s tests -v
bash scripts/demo.sh
```

BotArch is distributed under the [MIT License](LICENSE).
