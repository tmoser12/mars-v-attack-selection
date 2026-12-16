"""Regenerate every data figure and results table of the post (no API calls)."""
import finding1_side_tasks
import finding2_eci_frontier
import finding2_generations
import finding3_elicitation
import finding4_protocols
import replication

for module in (finding1_side_tasks, finding2_generations, finding2_eci_frontier, finding3_elicitation,
               finding4_protocols, replication):
    print(module.__name__)
    module.main()
