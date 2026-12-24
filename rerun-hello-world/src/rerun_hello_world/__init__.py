"""rerun-hello-world — first step of the food-factory digital twin.

Proves the Rerun log -> view -> record -> replay loop and previews the
twin's entity-path conventions: ``world/`` static scene, ``cam/`` feeds,
``erp/`` business data, all sharing one timeline. See MISSION.md.
"""

from rerun_hello_world.hello import main

__all__ = ["main"]