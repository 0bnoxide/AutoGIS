# Agent decisions for 2027-01-02 (UTC)

## Isolate the opt-in CAD smoke check (#753, #745)

**Decision.** Only the Windows Pro 3.6.1 smoke worker waits in a final
Python exit callback for its parent to stop it. The parent checks both
the result from its private pipe and the actual process exit. No production
tool, qualification tier or license setting changes.

**Reasoning.** The December processes still reported zero while their
Windows handles remained unsignalled. The toolbox import alone exited
normally. A timeout after native DLL detach starts can leave a process
behind. Waiting after the tool, workspace cleanup and ArcPy exit hooks
keeps the child stoppable. A timeout during the run is a failure.

**Revisit if** a patched runtime can repeatedly export and exit normally,
or another Pro version exhibits the same hang.
