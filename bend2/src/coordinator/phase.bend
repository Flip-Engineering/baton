import Base

def execute(db: String, session: String, +verb: String, args: List<String>) -> IO(Unit):
  IO.die(Unit,2,verb ++ " has no implementation in this revision.")
