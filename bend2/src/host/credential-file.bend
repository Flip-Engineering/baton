import Base

def CredentialFile.acquire(directory: String) -> IO(Result<&1,&1,U32 & String,U32 & (U32 & U32)>):
  import "./credential-file.c"

def CredentialFile.release(directory: String, oauth: U32, legacy: U32, storage: U32) -> IO(Result<&1,&1,U32 & String,Unit>):
  import "./credential-file.c"

def CredentialFile.prepare(path: String, directory: String, oauth: U32, legacy: U32, storage: U32) -> IO(Result<&1,&1,U32 & String,Unit>):
  import "./credential-file.c"

def CredentialFile.publish(path: String, directory: String, value: String, oauth: U32, legacy: U32, storage: U32) -> IO(Result<&1,&1,U32 & String,Unit>):
  import "./credential-file.c"
