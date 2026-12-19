# GUI services layer: pipeline/IO/threading helpers extracted from surveillance/server/app.py.
#
# Import direction is one-way and must stay that way (REFACTOR-PLAN §5):
#   state <- logging_setup <- services <- routes <- app
# Services may import surveillance.server.state and surveillance.server.logging_setup; they must NOT import
# surveillance.server.app or the surveillance.server.routes blueprints.
#
# Author: Bloodawn (KheivenD), 2026-06-02 (gui refactor - TASK 1.2).
