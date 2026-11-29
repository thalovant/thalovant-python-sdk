# Porting: an ask the hub finishes without speaking (Python 0.14.1)

The hub marks a request handled and sends no speech for a "stop" and for
commands that only act. Every SDK raises its ordinary timeout for it.

What Python does now, for the others to match:

1. A distinct error type, a subtype of the timeout error, raised only when the
   hub **finished** the request (`ovos.utterance.handled`, or
   `hive.query.complete`) with no speech and no intent failure. A deadline that
   passes with no answer stays a plain timeout.
2. A long-lived session keeps its connection on it, as it does on a refusal.
   A hub that answered is a live hub; closing the link loses whatever the hub
   sends while the next one is built.

Where the other SDKs have no session wrapper, only point 1 applies.
