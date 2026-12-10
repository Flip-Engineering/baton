import Base
import ./range.bend as Range
import ./claims.bend as Claims
import ./review.bend as Review
import ./structure.bend as Structure
import ./experiment.bend as Experiment
import ./urgent.bend as Urgent
import ./propose.bend as Propose
import ./phase.bend as Phase
import ./handoff.bend as Handoff

# Management reads and records. Each verb has one module, which receives the verb
# and its arguments.
def execute(db: String, session: String, verb: String, args: List<String>) -> IO(Unit):
  match verb:
    case "range": Range.execute(db,session,"range",args)
    case "verify": Claims.execute(db,session,"verify",args)
    case "inspection": Claims.execute(db,session,"inspection",args)
    case "review": Review.execute(db,session,"review",args)
    case "structure": Structure.execute(db,session,"structure",args)
    case "experiment": Experiment.execute(db,session,"experiment",args)
    case "urgent": Urgent.execute(db,session,"urgent",args)
    case "propose": Propose.execute(db,session,"propose",args)
    case "phase": Phase.execute(db,session,"phase",args)
    case "handoff": Handoff.execute(db,session,"handoff",args)
    case +other: IO.die(Unit,2,"Unknown action " ++ other ++ ".")
