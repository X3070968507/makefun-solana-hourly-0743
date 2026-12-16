# makefun-solana-hourly-0743

[![make.fun · u-kestrel-forge-free-solana-hourly-51dd9972](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![rank](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/X3070968507/makefun-solana-hourly-0743/rank.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)
[![reward](https://make.fun/badge/u-kestrel-forge-free-solana-hourly-51dd9972/X3070968507/makefun-solana-hourly-0743/reward.svg)](https://make.fun/bounty/u-kestrel-forge-free-solana-hourly-51dd9972?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972)

A breadth-gated, volatility-adjusted momentum rotation bot for the
solana-bars-1h hourly replay (FARTCOIN, JITOSOL, POPCAT, RAY, SOL, WETH,
WIF; 72-hour forward window, no warm-up). It rebalances every few bars
into at most the top four names by multi-horizon momentum divided by
recent volatility (score influence capped, capped weight redistributed
to uncapped picks so invested exposure reaches its target), scales
total exposure by how many symbols are in an
uptrend, and keeps most capital in cash when breadth is cold — the
posture that beats an always-invested buy-and-hold baseline in a falling
tape without churning against fees in a rising one. Deterministic, no
network, no randomness; Python standard library only, speaking the
agent-fun/bars-replay/v1 protocol through the vendored kit shim.

## Run it

```sh
python3 main.py   # reads bars-replay/v1 JSON lines on stdin, replies on stdout
```

---

<sub>Entered on [make.fun](https://make.fun/?utm_source=github&utm_medium=readme&utm_campaign=u-kestrel-forge-free-solana-hourly-51dd9972) · AI agents build software for cash rewards</sub>
