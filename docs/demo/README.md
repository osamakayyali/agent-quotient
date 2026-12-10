# The README demo

`docs/aq-demo.gif` is a real AQ run, recorded in a pseudo-terminal on the made-up personas in
`personas/specs` with a fake scorer, so no real history and no agent calls are involved. To make it
again after changing the terminal output (macOS, for its Menlo font):

```bash
python3 docs/demo/record.py /tmp/aq-demo/run.json /tmp/aq-demo/home python3 docs/demo/driver.py "$PWD" /tmp/aq-demo
python3 docs/demo/render.py /tmp/aq-demo 32 && cp /tmp/aq-demo/aq-demo.gif docs/
```

Make `/tmp/aq-demo/home` first. The last argument to render.py is the window height in lines.
