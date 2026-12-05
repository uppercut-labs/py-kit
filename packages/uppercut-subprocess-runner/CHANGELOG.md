# Changelog

## 1.0.1

- Fix: `run` now closes the child's stdin, stdout and stderr pipes after every run. Before, a timeout kill of a process tree (and any normal run) left the pipes to the garbage collector, which showed up as `ResourceWarning: unclosed file`.

## 1.0.0

- First release.
