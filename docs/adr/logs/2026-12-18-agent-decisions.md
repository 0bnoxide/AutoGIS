# Agent decisions for 2026-12-18

## Windows laptop layout (#697)

**Decision** Keep Run and its hint together and put Add and pause-on-warning
in the workflow header. Use the existing panel stylesheet with QFrame.

**Reasoning** Putting all actions on the Run row clipped the hint with wide
fonts. The workflow header stays available even with no steps. A grab of an
isolated panel showed a fill that was missing from the complete window, so
the regression test renders the full client.

**Revisit if** Additional workflow controls or longer labels crowd the header.
