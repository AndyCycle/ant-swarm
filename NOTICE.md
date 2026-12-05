# Attribution and scope

The Ant Swarm library, examples and original adapters in this repository are provided under the MIT license in LICENSE.

The design was inspired by environment-mediated coordination (stigmergy) and Jacob Sansbury's description of Spawn: [original article](https://x.com/jsnnsa/status/2115623382721126826), [text mirror](https://teapawt.org/jsnnsa/article/2115623382721126826). This repository implements a small experimental interpretation. The article's business output and model comparisons are not independently verified here.

The following independently maintained frameworks and benchmarks informed the local evaluation:

- [Loopx](https://github.com/loopx-project/loopx), commit `8f6e88cb2a0fb76aba32bce979ba51293c1981f8`.
- [mini-SWE-agent](https://github.com/SWE-agent/mini-swe-agent), version 2.4.6.
- [SWE-bench](https://github.com/SWE-bench/SWE-bench) and [SWE-bench Multilingual](https://huggingface.co/datasets/SWE-bench/SWE-bench_Multilingual).
- [BigCodeBench](https://github.com/bigcode-project/bigcodebench).
- [BIRD](https://bird-bench.github.io/).
- [InfiAgent / DABench](https://github.com/InfiAgent/InfiAgent).
- [ALFWorld](https://github.com/alfworld/alfworld).
- [ScienceWorld](https://github.com/allenai/ScienceWorld).
- [AppWorld](https://github.com/StonyBrookNLP/appworld).
- [InterCode](https://github.com/princeton-nlp/intercode).

These projects and their data retain their own licenses. Downloaded dependencies, benchmark datasets, reference files and Docker images are not bundled in this Git repository. Some research scripts contain small hand-written reference probes for checking scorers; those probes are not exposed to benchmark candidates. The published evaluation files contain this project's measurements and public task identifiers.

Earlier research adapters also reference BFCL, CooperBench, AgentDojo, LangGraph, AutoGen and Aider. Their upstream source locations are recorded in the corresponding adapter scripts; using those scripts requires the respective projects and licenses.
