# Command Center

One screen for people and coding agents working on the same project: a live board, a 3D map of your code, voice rooms, and file locks that stop two agents from editing the same thing.

![The board with the 3D code map open](docs/screenshot.png)

- **Board** with live cursors, sticky notes and ink. Everyone sees changes as they happen.
- **Floating windows** that snap, dock into tabs and come back after a reload.
- **3D code map** of your repository: files as points, real references as lines.
- **Code search** by exact words and by meaning. It runs on a CPU and answers in milliseconds.
- **Voice rooms** directly between browsers, with no media server.
- **Locks and handoffs** for agents, through MCP, a small command line tool or plain HTTP.

## Try it

```sh
docker compose up --build      # then open http://127.0.0.1:8094
```

It starts with made-up sample data. For a version with no server at all, run `python3 tools/build_command_center_demo.py site` and open it through any static web host.

## Map and search your own code

```sh
pip install -r requirements.txt
python3 command_center/codeindex.py build --repo /path/to/your/repo --out index
docker compose restart
```

Add `--model DIR` with a [model2vec](https://github.com/MinishLab/model2vec) model to search by meaning too. The indexer skips lines that look like secrets, but only index repositories that everyone who can open the page may read.

## Show your own tasks and hosts

Write a class with `snapshot()`, `update_task()` and `refresh_fleet()`, then set `CC_SOURCE=your_module:YourClass`. `examples/json_source.py` is a complete one that reads a JSON file.

## Connect an agent

```sh
claude mcp add --transport http command-center http://127.0.0.1:8094/mcp
```

Any MCP client works. To refuse commits that touch a file somebody else has locked, copy `tools/git-hooks/pre-commit` into `.git/hooks/`. If the server is down the hook lets the commit through.

## Before you put it on a network

There is no login. Anyone who can reach the page can read everything on it and change the board, so keep it on a private network or behind something that authenticates. Browsers only allow the microphone on `https://` or `localhost`; set `CC_TLS_CERT` and `CC_TLS_KEY` to serve HTTPS. Voice needs browsers that can reach each other directly, because there is no relay server.
