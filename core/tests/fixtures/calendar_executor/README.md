Test-only copy of `executor/protocol.py`, the request-contract validator of an optional, separate calendar executor
(`ruby-calendar-executor` contract v1, executor release 0.2.0; it accepts the optional `taint` / `evidence_sources`
fields Ruby 0.18.1 and later write). It is not shipped and Ruby does not import it at runtime. This copy uses this
release's protected work lane naming (`work` / `WORK`), so it is no longer byte-identical to the executor's own file.
This test fixture is included under the repository’s MIT license. Used only by Ruby's tests to
prove that the requests Ruby writes validate against the executor's v1 contract. Set
`RUBY_CAL_EXECUTOR_PROTOCOL=<path to protocol.py>` to test against a different executor copy (read-only; no bytecode
is written).
