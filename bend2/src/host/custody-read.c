/* Bound passive observation for issue #712. Included after the host definitions. */
#include <sqlite3.h>
#include <stdarg.h>

enum { BO_COLUMNS=16, BO_SESSION=0, BO_ATTEMPT=1, BO_MODE=2, BO_DIRECTORY=3,
       BO_PHASE=4, BO_STATUS=5, BO_NATIVE=6, BO_RECORDED=15 };
typedef struct BrObservation {
  struct BrObservation *next;
  char *column[BO_COLUMNS];
  int null_column[BO_COLUMNS],directory_fd,final_row,directory_error;
  struct stat directory_stat;
  BrBirth saved,current;
  int birth_error,current_error,lifetime_error,ready_error,ready,birth_match;
  const char *native_state,*registration,*readiness;
  BrOwnerRecord owner;
  BrOwnerState job;
  int owner_error,owner_answered,job_registered,owner_final;
  /* The birth triple the answering keeper recorded for its native, when the
     owner speaks the birth-witness reply. Cross-checked against the retained
     birth file before any accepted generation. */
  BrBirth owner_birth;
  int owner_birth_set,owner_birth_monitor,owner_birth_legacy;
  BrAdmission admission;
  int admission_error,admission_match,admission_tuple;
  struct stat guard_stat;
  int guard_found,guard_error,guard_match,guard_mismatch;
  uint64_t manifest_digest,bootstrap_digest;
  int manifest_error,bootstrap_error,files_final;
  char *status_hex;
  BrLifecycle lifecycle;int lifecycle_error;
  uint64_t status_digest;int status_digest_error;
  int status_error,status_value,status_present,status_conflict;
  unsigned int status_mode;
  uint64_t status_dev,status_ino;
  /* Keeper-recorded native pid cross-check: 1 agrees, 0 unchecked (no pid file
     or no birth to check against), -1 disagrees or is unreadable. */
  int pid_match,pid_error;
  char pid_text[64];size_t pid_length;
  uint64_t spool_bytes,checkpoint_offset;
  int spool_error,checkpoint_error,control_error,control_present;
  int unknown_ending,unknown_error;
  sqlite3_str *errors;
  int error_count,errors_broken,projected;
  /* Whole-call refusal: an allocation failure anywhere in capture, probing,
     escaping, JSON or error building fails the command instead of
     returning a successful per-row envelope that silently lost facts. */
  int fatal;
} BrObservation;
/* One captured admitted session identity: the trigger-minted incarnation is
   the durable witness (deletion keeps its tombstone, so recreation mints a
   strictly larger number); rowid plus the full route tuple is only the
   legacy fallback for sessions that predate the witness. All facts the
   projection discloses are read under the single observation transaction,
   so the capture and the projection share one coherent snapshot. */
typedef struct BoSession {
  char *id,*parent,*harness,*model,*effort,*native;
  char *endpoint,*workspace,*branch,*base,*task,*messages;
  int size[12];
  long long rowid,incarnation;
  int incarnation_set;
  struct BoSession *next;
} BoSession;
typedef struct {
  char *database,*selection,*sessions_sql,*legacy_sessions_sql,*recheck_sql,*legacy_recheck_sql,*projection,*output,*detail;
  const char *stage,*fail_stage;
  size_t length;
  int error,error_is_sqlite,error_set,database_fd,database_match,final_error,fatal;
  struct stat database_stat;
  sqlite3 *db;
  BrObservation *rows;
  BoSession *sessions;
} BrObservationCall;

/* Returns nonzero when the value cannot be encoded. Every builder refuses its
   whole output on allocation failure rather than emitting partial JSON. */
static int bo_string(sqlite3_str *out,const char *value) {
  if(!value){sqlite3_str_appendall(out,"null");return 0;}
  char *escaped=br_json_escape(value);
  if(!escaped)return ENOMEM;
  sqlite3_str_appendf(out,"\"%s\"",escaped);free(escaped);
  return 0;
}
/* The first failure cause wins: later stages keep the original exact code,
   domain and text instead of pairing a follow-on code with a stale cause. A
   cause whose text cannot be recorded degrades to ENOMEM rather than to a
   mismatched pairing. */
static void bo_fail(BrObservationCall *call,int code,int is_sqlite,const char *text) {
  if(call->error_set)return;
  call->error_set=1;call->error=code;call->error_is_sqlite=is_sqlite;
  call->fail_stage=call->stage?call->stage:"admission";
  call->detail=NULL;
  if(text) {
    call->detail=strdup(text);
    if(!call->detail){call->error=ENOMEM;call->error_is_sqlite=0;}
  }
}
/* The stage names the phase whose first failure the whole-call error
   reports, so a failure carries its true stage instead of a generic
   observation error. */
static void bo_stage(BrObservationCall *call,const char *stage) {
  call->stage=stage;
}
/* Any allocation failure in capture, probing, escaping, JSON or error
   building fails the whole command: frozen220 forbids successful views
   that silently lost facts to allocation loss. */
static void bo_fatal_scan(BrObservationCall *call) {
  if(call->error_set)return;
  for(BrObservation *row=call->rows;row;row=row->next)
    if(row->fatal){bo_fail(call,ENOMEM,0,"out of memory during observation");return;}
}
static int bo_prepare(sqlite3 *db,const char *sql,sqlite3_stmt **stmt);
static void bo_u64(sqlite3_str *out,uint64_t value) {
  sqlite3_str_appendf(out,"\"%llu\"",(unsigned long long)value);
}
/* Strict RFC 3629 validation. Stored facts must be valid UTF-8; anything else
   is refused at capture rather than emitted as invalid public JSON. */
static int bo_utf8(const char *value,size_t length) {
  size_t i=0;
  while(i<length) {
    unsigned char c=(unsigned char)value[i];
    size_t need;uint32_t low,mask;
    if(c<0x80){i++;continue;}
    else if(c>=0xC2 && c<=0xDF){need=1;low=0x80;mask=0x1F;}
    else if(c>=0xE0 && c<=0xEF){need=2;low=0x800;mask=0x0F;}
    else if(c>=0xF0 && c<=0xF4){need=3;low=0x10000;mask=0x07;}
    else return 0;
    if(i+need>=length)return 0;
    uint32_t v=(uint32_t)(c&mask);
    for(size_t k=1;k<=need;k++) {
      unsigned char d=(unsigned char)value[i+k];
      if(d<0x80 || d>0xBF)return 0;
      v=(v<<6)|(uint32_t)(d&0x3F);
    }
    if(v<low || (v>=0xD800 && v<=0xDFFF) || v>0x10FFFF)return 0;
    i+=need+1;
  }
  return 1;
}
/* Transient error text passes through when it is valid UTF-8. Bytes that are
   not valid UTF-8 are hex-encoded as a whole: no cause byte is dropped or
   silently replaced, and the entry names the hex-bytes transport so the exact
   bytes stay recoverable. A NULL return means allocation failure, never
   cleaned text. */
static char *bo_hex_copy(const char *text) {
  static const char digits[]="0123456789abcdef";
  size_t length=strlen(text);
  char *hex=malloc(length*2+1);if(!hex)return NULL;
  for(size_t i=0;i<length;i++) {
    unsigned char c=(unsigned char)text[i];
    hex[2*i]=digits[c>>4];hex[2*i+1]=digits[c&0xF];
  }
  hex[length*2]=0;return hex;
}
/* Returns NULL both when there is no text and when encoding fails to
   allocate; callers refuse output on allocation failure rather than
   substituting a misleading string. Sets *hex when the returned text is
   hex-encoded bytes rather than the original string. */
static const char *bo_detail_text(const char *text,char **owned,int *hex) {
  *owned=NULL;*hex=0;
  if(!text)return NULL;
  if(bo_utf8(text,strlen(text)))return text;
  *owned=bo_hex_copy(text);
  if(*owned)*hex=1;
  return *owned;
}
static void bo_error_domain(BrObservation *row,const char *stage,const char *domain,int code,const char *text) {
  if(!code)return;
  if(code==ENOMEM)row->fatal=1;
  if(!row->errors)row->errors=sqlite3_str_new(NULL);
  if(!row->errors){row->errors_broken=1;row->fatal=1;return;}
  char *owned=NULL;int hex=0;const char *shown=bo_detail_text(text?text:strerror(code),&owned,&hex);
  /* A failed allocation leaves no text to record; the broken flag refuses the
     envelope and the fatal flag refuses the whole command instead of
     emitting an entry with missing fields. */
  if(!shown){free(owned);row->errors_broken=1;row->fatal=1;return;}
  if(row->error_count++)sqlite3_str_appendall(row->errors,",");
  sqlite3_str_appendall(row->errors,"{\"stage\":");
  if(bo_string(row->errors,stage)){free(owned);row->errors_broken=1;row->fatal=1;return;}
  sqlite3_str_appendall(row->errors,",\"domain\":");
  if(bo_string(row->errors,domain)){free(owned);row->errors_broken=1;row->fatal=1;return;}
  sqlite3_str_appendf(row->errors,",\"code\":%d,\"text\":",code);
  if(bo_string(row->errors,shown)){free(owned);row->errors_broken=1;row->fatal=1;return;}
  if(hex)sqlite3_str_appendall(row->errors,",\"textEncoding\":\"hex-bytes\"");
  sqlite3_str_appendall(row->errors,",\"source\":\"host\",\"qualification\":\"unavailable\"}");
  free(owned);
  if(sqlite3_str_errcode(row->errors)){row->errors_broken=1;row->fatal=1;}
}
static void bo_error(BrObservation *row,const char *stage,int code,const char *text) {
  bo_error_domain(row,stage,"errno",code,text);
}
static void bo_error_sqlite(BrObservation *row,const char *stage,int code,const char *text) {
  bo_error_domain(row,stage,"sqlite",code,text);
}
static int bo_same_stat(struct stat a,struct stat b) {
  return a.st_dev==b.st_dev && a.st_ino==b.st_ino;
}
/* Record opens never block on a substituted FIFO: O_NONBLOCK makes the open
   succeed and the typed readers below fail shut instead of hanging. */
static int bo_open(BrObservation *row,const char *name) {
  if(row->directory_fd<0){errno=row->directory_error;return -1;}
  return openat(row->directory_fd,name,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
}
static int bo_fixed(BrObservation *row,const char *name,void *value,size_t size) {
  int fd=bo_open(row,name);if(fd<0)return errno;
  int error=br_read_all(fd,value,size);struct stat st;
  if(!error && fstat(fd,&st))error=errno;
  if(!error && (!S_ISREG(st.st_mode) || st.st_size!=(off_t)size))error=EINVAL;
  close(fd);return error;
}
/* Retained-record digests read regular files only: a directory or socket at a
   record name is a type error with its exact errno preserved, never record
   bytes. */
static int bo_digest(BrObservation *row,const char *name,uint64_t *digest) {
  int fd=bo_open(row,name);if(fd<0)return errno;
  struct stat st;
  int error=0;
  if(fstat(fd,&st))error=errno;
  else if(!S_ISREG(st.st_mode))error=EINVAL;
  unsigned char bytes[4096];uint64_t value=0xcbf29ce484222325ULL;
  if(!error) for(;;) {
    ssize_t n=read(fd,bytes,sizeof(bytes));
    if(n<0 && errno==EINTR)continue;
    if(n<0){error=errno;break;}
    if(!n)break;
    for(ssize_t i=0;i<n;i++){value^=bytes[i];value*=0x100000001b3ULL;}
  }
  close(fd);if(!error)*digest=value;return error;
}
/* Re-reads the receipt identity without its bytes: the device, inode and mode
   must equal the probe's, or the file was replaced between probe and
   projection. Returns 0 on identity match, an errno otherwise. */
static int bo_status_identity(BrObservation *row) {
  int fd=bo_open(row,"status");if(fd<0)return errno;
  struct stat st;
  int error=0;
  if(fstat(fd,&st))error=errno;
  else if(!S_ISREG(st.st_mode))error=EINVAL;
  else if((uint64_t)st.st_dev!=row->status_dev || (uint64_t)st.st_ino!=row->status_ino ||
      (unsigned int)st.st_mode!=row->status_mode)error=ESTALE;
  close(fd);return error;
}
/* Re-reads the keeper pid record bytes: they must equal the probe's bytes, or
   the record changed between probe and projection. */
static int bo_pid_recheck(BrObservation *row) {
  int fd=bo_open(row,"native.pid");if(fd<0)return errno;
  char current[64];size_t length=0;int error=0;
  for(;;) {
    ssize_t n=read(fd,current+length,sizeof(current)-length);
    if(n<0 && errno==EINTR)continue;
    if(n<0){error=errno;break;}
    if(!n)break;
    length+=(size_t)n;
    if(length>=sizeof(current)){error=EOVERFLOW;break;}
  }
  close(fd);
  if(error)return error;
  if(length!=row->pid_length || memcmp(current,row->pid_text,length))return ESTALE;
  return 0;
}
/* IPC discovery reads every configured location without creating directories.
   The held database identity selects the owner key and validates the published
   record, so a path replaced after the held open cannot redirect the query. */
static int br_observation_connect_stat(const struct stat *dbstat,BrOwnerRecord *record,int *socket_out) {
  *socket_out=-1;
  char *paths[3]={NULL,NULL,NULL};
  const char *runtime=getenv("XDG_RUNTIME_DIR"),*home=getenv("HOME");
  if(runtime && *runtime)paths[0]=br_path(runtime,"baton2");
  paths[1]=sqlite3_mprintf("/tmp/baton2-%u",(unsigned)geteuid());
  if(home && *home)paths[2]=br_path(home,".local/state/baton2");
  /* An optional location that fails to allocate is skipped while a later
     location can still connect; but when nothing connects, that allocation
     loss must surface as ENOMEM rather than a misleading ENOENT. */
  int oom=(runtime && *runtime && !paths[0]) || (home && *home && !paths[2]);
  char *key=br_owner_key((uint64_t)dbstat->st_dev,(uint64_t)dbstat->st_ino);
  int result=ENOENT;
  if(!paths[1] || !key)result=ENOMEM;
  else for(int i=0;i<3;i++) {
    if(!paths[i])continue;
    struct stat info;
    if(lstat(paths[i],&info)) {if(errno!=ENOENT)result=errno;continue;}
    if(!S_ISDIR(info.st_mode) || info.st_uid!=geteuid() || (info.st_mode&0077)) {result=EPERM;break;}
    char *path=br_ipc_path(paths[i],key,".record");
    if(!path){result=ENOMEM;break;}
    int error=br_owner_record_read(paths[i],path,record);free(path);
    if(error==ENOENT)continue;
    if(error){result=error;break;}
    if(!memchr(record->socket,0,sizeof(record->socket)) || !record->token || !record->epoch || record->pid<=0) {result=EINVAL;break;}
    if(record->device!=(uint64_t)dbstat->st_dev || record->inode!=(uint64_t)dbstat->st_ino) {result=ESTALE;break;}
    struct sockaddr_un address;
    result=br_socket_address(&address,record->socket);if(result)break;
    int fd=socket(AF_UNIX,SOCK_STREAM,0);if(fd<0){result=errno;break;}
    fcntl(fd,F_SETFD,FD_CLOEXEC);
    if(connect(fd,(struct sockaddr *)&address,sizeof(address))) {result=errno;close(fd);break;}
    *socket_out=fd;result=0;break;
  }
  if(result!=0 && oom && result==ENOENT)result=ENOMEM;
  free(paths[0]);sqlite3_free(paths[1]);free(paths[2]);free(key);return result;
}
static int br_observation_connect(const char *database,BrOwnerRecord *record,int *socket_out) {
  struct stat dbstat;if(stat(database,&dbstat))return errno;
  return br_observation_connect_stat(&dbstat,record,socket_out);
}
/* Reads the session guard file for this database and session without creating
   directories, acquiring locks, or starting an owner. The suffix repeats the
   session-lock naming so the observer stats the same file the admitter held.
   Returns 0 with found set when a trusted directory holds the guard, ENOENT
   when no location holds it, or the first filesystem error observed. */
static int bo_guard_stat(const struct stat *dbstat,const char *session,struct stat *guard,int *found) {
  *found=0;
  size_t length=session?strlen(session):0;
  char *suffix=malloc(7+length*2);
  char *key=br_owner_key((uint64_t)dbstat->st_dev,(uint64_t)dbstat->st_ino);
  if(!suffix || !key){free(suffix);free(key);return ENOMEM;}
  memcpy(suffix,".lock-",6);
  for(size_t i=0;i<length;i++) {
    unsigned char c=(unsigned char)session[i];
    suffix[6+i*2]="0123456789abcdef"[c>>4];
    suffix[7+i*2]="0123456789abcdef"[c&15];
  }
  suffix[6+length*2]=0;
  const char *runtime=getenv("XDG_RUNTIME_DIR"),*home=getenv("HOME");
  char *paths[3]={NULL,NULL,NULL};
  if(runtime && *runtime)paths[0]=br_path(runtime,"baton2");
  paths[1]=sqlite3_mprintf("/tmp/baton2-%u",(unsigned)geteuid());
  if(home && *home)paths[2]=br_path(home,".local/state/baton2");
  int oom=(runtime && *runtime && !paths[0]) || (home && *home && !paths[2]);
  int result=ENOENT;
  if(paths[1]) for(int i=0;i<3;i++) {
    if(!paths[i])continue;
    struct stat info;
    if(lstat(paths[i],&info)) {if(errno!=ENOENT && result==ENOENT)result=errno;continue;}
    if(!S_ISDIR(info.st_mode) || info.st_uid!=geteuid() || (info.st_mode&0077)) {result=EPERM;break;}
    char *path=br_ipc_path(paths[i],key,suffix);
    if(!path){result=ENOMEM;break;}
    /* The admitter stats the opened guard, so a symlinked guard resolves the
       same way here; directory trust above still applies. */
    if(stat(path,guard)) {if(errno!=ENOENT && result==ENOENT)result=errno;free(path);continue;}
    free(path);*found=1;result=0;break;
  }
  else result=ENOMEM;
  if(result!=0 && oom && result==ENOENT)result=ENOMEM;
  free(paths[0]);sqlite3_free(paths[1]);free(paths[2]);free(suffix);free(key);
  return result;
}
/* The extended birth-witness reply shape. Only the length distinguishes it
   from the base keeper state on the wire. */
typedef struct {
  BrOwnerState base;
  int32_t birth_pid;
  uint32_t birth_set;
  uint64_t birth_first,birth_second;
  uint32_t birth_monitor;
} BoOwnerBirthState;
static int bo_owner_parse(int socket,BrOwnerRecord *record,BrInstanceFrame *reply,BrOwnerState *state,BrBirth *birth,int *birth_set,int *birth_monitor,int *birth_legacy,int *answered,int *registered) {
  *birth_set=0;*birth_monitor=0;*birth_legacy=0;
  if(reply->owner!=record->token || reply->epoch!=record->epoch)return ESTALE;
  *answered=1;
  if(reply->op==BI_HELLO) {
    if(reply->length==sizeof(BoOwnerBirthState)) {
      BoOwnerBirthState wide;
      int error=br_read_all(socket,&wide,sizeof(wide));
      if(error)return error;
      *state=wide.base;
      if(state->owner!=record->token || state->epoch!=record->epoch ||
         state->attempt!=reply->attempt || state->generation!=reply->generation ||
         !state->attempt || state->observing>1 || state->status_known>1 ||
         wide.birth_set>1 || wide.birth_monitor>1)return EPROTO;
      if(wide.birth_set) {
        birth->pid=wide.birth_pid;birth->first=wide.birth_first;birth->second=wide.birth_second;
        *birth_set=1;*birth_monitor=wide.birth_monitor?1:0;
      }
      *registered=1;return 0;
    }
    /* A preceding owner sends the previous wide shape without the monitor
       flag: admit it as its supported older witness with legacy provenance.
       A legacy witness is never spawn evidence for acceptance, and its wait
       is never silently dropped either. */
    if(reply->length==sizeof(BoOwnerBirthState)-sizeof(uint32_t)) {
      struct {BrOwnerState base;int32_t birth_pid;uint32_t birth_set;uint64_t birth_first,birth_second;} old;
      int error=br_read_all(socket,&old,sizeof(old));
      if(error)return error;
      *state=old.base;
      if(state->owner!=record->token || state->epoch!=record->epoch ||
         state->attempt!=reply->attempt || state->generation!=reply->generation ||
         !state->attempt || state->observing>1 || state->status_known>1 ||
         old.birth_set>1)return EPROTO;
      if(old.birth_set) {
        birth->pid=old.birth_pid;birth->first=old.birth_first;birth->second=old.birth_second;
        *birth_set=1;*birth_legacy=1;
      }
      *registered=1;return 0;
    }
    if(reply->length!=sizeof(*state))return EPROTO;
    int error=br_read_all(socket,state,sizeof(*state));
    if(error)return error;
    if(state->owner!=record->token || state->epoch!=record->epoch ||
       state->attempt!=reply->attempt || state->generation!=reply->generation ||
       !state->attempt || state->observing>1 || state->status_known>1)return EPROTO;
    *registered=1;return 0;
  }
  if(reply->op==BI_REPLY) {
    if(reply->error==ENOENT) {if(reply->length)return EPROTO;return 0;}
    if(reply->error)return reply->error;
    return EPROTO;
  }
  return EPROTO;
}
static int bo_owner_query(const struct stat *held,const char *directory,BrOwnerRecord *record,BrOwnerState *state,BrBirth *birth,int *birth_set,int *birth_monitor,int *birth_legacy,int *answered,int *registered) {
  *answered=0;*registered=0;*birth_set=0;*birth_monitor=0;*birth_legacy=0;
  int socket=-1;int error=br_observation_connect_stat(held,record,&socket);
  if(!error)error=br_exchange_timeout(socket);
  if(error){if(socket>=0)close(socket);return error;}
  /* Ask for the birth-witness reply first. An old owner answers EINVAL for
     the unknown op, and only then does the observer fall back to the base
     attach. ENOENT and every other answer is the real verdict. */
  BrInstanceFrame reply={0};
  error=br_instance_exchange(socket,(BrInstanceFrame){.op=BI_ATTACH2,.owner=record->token,
    .epoch=record->epoch,.length=strlen(directory)+1},directory,-1,&reply);
  if(!error)error=bo_owner_parse(socket,record,&reply,state,birth,birth_set,birth_monitor,birth_legacy,answered,registered);
  if(error==EINVAL) {
    /* Owner-control replies are one-shot: the owner closes a non-subscribed
       socket after its answer, so the fallback needs a fresh connection with
       the incarnation rebound rather than the dying socket. */
    close(socket);socket=-1;
    memset(&reply,0,sizeof(reply));*answered=0;*registered=0;*birth_set=0;*birth_monitor=0;*birth_legacy=0;
    error=br_observation_connect_stat(held,record,&socket);
    if(!error)error=br_exchange_timeout(socket);
    if(!error)error=br_instance_exchange(socket,(BrInstanceFrame){.op=BI_ATTACH,.owner=record->token,
      .epoch=record->epoch,.length=strlen(directory)+1},directory,-1,&reply);
    if(!error)error=bo_owner_parse(socket,record,&reply,state,birth,birth_set,birth_monitor,birth_legacy,answered,registered);
  }
  if(socket>=0)close(socket);return error;
}
static void bo_admission(BrObservationCall *call,BrObservation *row) {
  int fd=bo_open(row,"admission");
  row->admission_error=fd<0?errno:0;
  if(fd<0)return;
  BrAdmission *a=&row->admission;struct stat st;
  int error=br_read_all(fd,a,sizeof(*a));
  if(!error && fstat(fd,&st))error=errno;
  if(!error && (memcmp(a->magic,BR_ADMISSION_MAGIC,8) || a->schema!=1 || a->reserved ||
       st.st_size<(off_t)sizeof(*a) || a->directory_length>SIZE_MAX-1 || a->directory_length!=(uint64_t)(st.st_size-sizeof(*a))))error=EINVAL;
  char *path=NULL;
  if(!error) {
    path=malloc((size_t)a->directory_length+1);
    if(!path)error=ENOMEM;
    else {
      error=br_read_all(fd,path,(size_t)a->directory_length);path[a->directory_length]=0;
      if(!error && strlen(path)!=(size_t)a->directory_length)error=EINVAL;
    }
  }
  close(fd);
  char *canonical=!error?realpath(row->column[BO_DIRECTORY],NULL):NULL;
  if(!error && !canonical)error=errno;
  if(!error && (strcmp(path,canonical) || br_admission_check(a,path,(size_t)a->directory_length)!=a->check))error=EINVAL;
  row->admission_tuple=0;
  if(!error)row->admission_tuple=a->attempt_device==(uint64_t)row->directory_stat.st_dev &&
    a->attempt_inode==(uint64_t)row->directory_stat.st_ino &&
    a->database_device==(uint64_t)call->database_stat.st_dev && a->database_inode==(uint64_t)call->database_stat.st_ino;
  if(!error)row->admission_match=row->admission_tuple;
  /* The admission states which session guard admitted the attempt. The observer
     holds no guard, so it stats the current guard for this session read-only
     and compares inode identity the same way admission verification does;
     device numbers can change after a remount. A legacy admission states no
     guard and stays neutral; a missing guard file is unavailable, never a
     match. Mismatch texts are emitted by the probe caller, not here, so the
     final recheck stays silent. */
  row->guard_found=0;row->guard_error=0;row->guard_match=0;row->guard_mismatch=0;
  if(!error && a->guard_inode) {
    row->guard_error=bo_guard_stat(&call->database_stat,row->column[BO_SESSION],&row->guard_stat,&row->guard_found);
    if(!row->guard_error && row->guard_found)
      row->guard_match=(uint64_t)row->guard_stat.st_ino==a->guard_inode;
    row->guard_mismatch=!row->guard_error && row->guard_found && !row->guard_match;
    row->admission_match=row->admission_match && row->guard_match;
  }
  free(canonical);free(path);row->admission_error=error;
}
/* Manifest schema check through the held directory, following the canonical
   versioned grammar: 8 magic bytes select six (RP1) or eight (RP2) lengths,
   then two flag words, then exactly the declared field bytes. Field zero
   holds the admitted native argv and field four the recovery argv; an RP2
   manifest additionally binds the prepared artifact name and SHA-256 digest,
   which the observer rehashes from the held directory. No recorded argv
   exists to link the native conversation UUID against, so argv linkage past
   structural validity stays an explicit unavailable link. */
static uint64_t bo_mix(uint64_t value,const unsigned char *bytes,size_t length) {
  for(size_t i=0;i<length;i++){value^=bytes[i];value*=0x100000001b3ULL;}
  return value;
}
static int bo_manifest_schema(BrObservation *row,uint64_t *digest) {
  int fd=bo_open(row,"manifest");if(fd<0)return errno;
  unsigned char magic[8];int error=br_read_all(fd,magic,sizeof(magic));
  int count=0;
  if(!error) {
    if(!memcmp(magic,"BATONRP1",8))count=6;
    else if(!memcmp(magic,"BATONRP2",8))count=8;
    else error=EINVAL;
  }
  uint64_t lengths[8]={0},total=8+8*(uint64_t)count+8;
  uint64_t value=bo_mix(0xcbf29ce484222325ULL,magic,sizeof(magic));
  unsigned char word[8];
  if(!error) for(int i=0;i<count;i++) {
    error=br_read_all(fd,word,sizeof(word));
    if(error)break;
    memcpy(&lengths[i],word,8);value=bo_mix(value,word,sizeof(word));
    if(lengths[i]>SIZE_MAX-1 || total>UINT64_MAX-lengths[i]){error=EOVERFLOW;break;}
    total+=lengths[i];
  }
  uint32_t keep_stdin=0,reserved=0;unsigned char flags[8];
  if(!error)error=br_read_all(fd,flags,sizeof(flags));
  /* keep_stdin is a boolean flag, so only 0 and 1 are supported grammar. The
     reserved word is accepted as-is: legacy manifests may carry a nonzero
     historical value that carries no observer semantics. */
  if(!error) {
    memcpy(&keep_stdin,flags,4);memcpy(&reserved,flags+4,4);
    (void)reserved;value=bo_mix(value,flags,sizeof(flags));
    if(keep_stdin>1)error=EINVAL;
  }
  char *field[8]={NULL};
  if(!error) for(int i=0;i<count;i++) {
    field[i]=calloc((size_t)lengths[i]+1,1);
    if(!field[i]){error=ENOMEM;break;}
    error=br_read_all(fd,field[i],(size_t)lengths[i]);
    if(error)break;
    value=bo_mix(value,(unsigned char *)field[i],(size_t)lengths[i]);
  }
  struct stat st;
  if(!error && fstat(fd,&st))error=errno;
  else if(!error && (!S_ISREG(st.st_mode) || (uint64_t)st.st_size!=total))error=EINVAL;
  if(!error) for(int i=0;i<count;i++) {
    size_t n=(size_t)lengths[i];
    if(i==0 || i==4) {if(!n || field[i][n-1] || !field[i][0]){error=EINVAL;break;}}
    else if(i!=3 && i!=7 && strlen(field[i])!=n){error=EINVAL;break;}
  }
  /* An RP2 manifest binds the prepared artifact bytes by SHA-256. The name is
     validated before use and the digest is rehashed from the held directory,
     so a substituted artifact or digest fails shut here. The artifact opens
     without following symlinks and must be a regular file, matching the
     canonical artifact verifier; exact open and stat failures keep their
     errno instead of collapsing into a grammar error. */
  if(!error && count==8) {
    size_t name_length=(size_t)lengths[6];
    if(lengths[7]!=32)error=EINVAL;
    else error=br_artifact_name_ok(field[6],name_length);
    if(!error) {
      int artifact=openat(row->directory_fd,field[6],O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
      if(artifact<0)error=errno;
      else {
        struct stat ast;
        if(fstat(artifact,&ast))error=errno;
        else if(!S_ISREG(ast.st_mode))error=EINVAL;
        else {
          BrSha256 sha;br_sha256_init(&sha);
          unsigned char chunk[4096];
          for(;;) {
            ssize_t n=read(artifact,chunk,sizeof(chunk));
            if(n<0 && errno==EINTR)continue;
            if(n<0){error=errno;break;}
            if(!n)break;
            br_sha256_update(&sha,chunk,(size_t)n);
          }
          unsigned char held[32];br_sha256_final(&sha,held);
          if(!error && memcmp(held,field[7],sizeof(held)))error=EINVAL;
        }
        close(artifact);
      }
    }
  }
  for(int i=0;i<count;i++)free(field[i]);
  close(fd);if(!error)*digest=value;return error;
}
/* Returns 0 when the pid record agrees, ENOENT when there is no pid record to
   check against, and an error otherwise. A disagreeing or unreadable record
   withholds generation acceptance through pid_match. */
static int bo_pid_check(BrObservation *row) {
  row->pid_match=0;row->pid_length=0;
  int fd=bo_open(row,"native.pid");
  /* A missing pid record is neutral toward legacy attempts, but a present
     record that cannot be opened withholds acceptance. The record must be a
     regular file before any byte is read from it. */
  if(fd<0){if(errno!=ENOENT)row->pid_match=-1;return errno;}
  struct stat st;
  if(fstat(fd,&st)){row->pid_match=-1;close(fd);return errno;}
  if(!S_ISREG(st.st_mode)){row->pid_match=-1;close(fd);return EINVAL;}
  char text[64];size_t length=0;int error=0;
  for(;;) {
    ssize_t n=read(fd,text+length,sizeof(text)-length);
    if(n<0 && errno==EINTR)continue;
    if(n<0){error=errno;break;}
    if(!n)break;
    length+=(size_t)n;
    if(length>=sizeof(text)){error=EOVERFLOW;break;}
  }
  close(fd);
  if(error){row->pid_match=-1;return error;}
  /* The keeper writes the decimal pid followed by one newline. */
  long value=0;int valid=length>=2 && text[length-1]=='\n';
  for(size_t i=0;valid && i+1<length;i++) {
    if(text[i]<'0' || text[i]>'9'){valid=0;break;}
    value=value*10+(text[i]-'0');
    if(value>INT32_MAX){valid=0;break;}
  }
  if(!valid || value<=0){row->pid_match=-1;return EINVAL;}
  memcpy(row->pid_text,text,length);row->pid_length=length;
  if(value!=row->saved.pid){row->pid_match=-1;return ESTALE;}
  row->pid_match=1;return 0;
}
static void bo_native(BrObservation *row) {
  row->native_state="unknown";row->registration="unavailable";row->readiness="unavailable";
  row->birth_error=bo_fixed(row,"native.birth",&row->saved,sizeof(row->saved));
  if(row->birth_error) {
    if(row->birth_error==ENOENT && !row->lifecycle_error && !row->lifecycle.latched && !row->lifecycle.cancelled)
      row->native_state="not-started";
    bo_error(row,"birth",row->birth_error,NULL);return;
  }
  /* The microsecond field is zero for a process born on a second boundary, so
     only the pid and the coarse stamp reject a zeroed birth record. */
  if(row->saved.pid<=0 || !row->saved.first) {
    row->birth_error=EINVAL;bo_error(row,"birth",EINVAL,"invalid saved native birth");return;
  }
  /* The keeper records the spawned pid in native.pid beside native.birth from
     the same spawn. A birth whose pid disagrees with that record names a
     different invocation than the retained directory admitted, so acceptance
     is withheld. A missing pid file is neutral toward legacy attempts. */
  row->pid_error=bo_pid_check(row);
  if(row->pid_error==ESTALE)bo_error(row,"birth",ESTALE,"native.pid disagrees with saved birth");
  else if(row->pid_error && row->pid_error!=ENOENT)bo_error(row,"birth",row->pid_error,NULL);
  int ended=0;int life=br_process_lifetime(row->saved.pid,&ended);
  if(life<0 && !ended) {row->lifetime_error=errno;bo_error(row,"lifetime",errno,NULL);return;}
  row->registration=ended?"already-ended":"registered";
  row->current_error=br_birth(row->saved.pid,&row->current);
  if(!row->current_error)row->birth_match=br_same_birth(row->saved,row->current)?1:-1;
  if(row->current_error && row->current_error!=ESRCH)bo_error(row,"birth-sample",row->current_error,NULL);
  if(ended || row->current_error==ESRCH || row->birth_match==-1) {
    row->native_state="ended";row->readiness=ended?"already-ended":"saved-generation-ended";
  } else if(!row->current_error && row->birth_match==1 && life>=0) {
    struct pollfd sample={life,POLLIN,0};int ready;
    do {ready=poll(&sample,1,0);}while(ready<0 && errno==EINTR);
    if(ready<0)row->ready_error=errno;
    else if(sample.revents&POLLNVAL)row->ready_error=EBADF;
    else if(sample.revents&POLLERR)row->ready_error=EIO;
    else if(sample.revents&(POLLIN|POLLHUP)) {row->ready=1;row->native_state="ended";row->readiness="exit-event";}
    else {row->native_state="alive";row->readiness="quiet";}
    bo_error(row,"lifetime-sample",row->ready_error,NULL);
  }
  if(life>=0)close(life);
}
static void bo_status(BrObservation *row) {
  int fd=bo_open(row,"status");row->status_error=fd<0?errno:0;
  if(fd<0){row->status_digest_error=row->status_error;bo_error(row,"status",row->status_error,NULL);return;}
  row->status_present=1;
  /* A failed stat is a failed read, not an unread file with assumed identity:
     without the descriptor identity the bytes cannot be bound to the retained
     receipt. Only a regular file is read at all. */
  struct stat status_info;
  if(fstat(fd,&status_info)){row->status_error=errno;row->status_digest_error=errno;close(fd);bo_error(row,"status",errno,NULL);return;}
  if(!S_ISREG(status_info.st_mode)){row->status_error=EINVAL;row->status_digest_error=EINVAL;close(fd);bo_error(row,"status",EINVAL,"status record is not a regular file");return;}
  row->status_mode=(unsigned int)status_info.st_mode;
  row->status_dev=(uint64_t)status_info.st_dev;
  row->status_ino=(uint64_t)status_info.st_ino;
  /* Retain all original bytes, including NUL, for an invalid status record. */
  sqlite3_str *hex=sqlite3_str_new(NULL);unsigned char bytes[4096];int error=0;
  row->status_digest=0xcbf29ce484222325ULL;
  for(;;) {
    ssize_t n=read(fd,bytes,sizeof(bytes));if(n<0 && errno==EINTR)continue;
    if(n<0){error=errno;break;}if(!n)break;
    for(ssize_t i=0;i<n;i++) {
      sqlite3_str_appendf(hex,"%02x",(unsigned)bytes[i]);
      row->status_digest^=bytes[i];row->status_digest*=0x100000001b3ULL;
    }
  }
  row->status_digest_error=error;
  row->status_hex=sqlite3_str_finish(hex);
  if(!row->status_hex)error=ENOMEM;
  if(!error) {
    size_t size=strlen(row->status_hex);unsigned value=0;size_t digits=0;int newline=0;
    for(size_t i=0;i<size;i+=2) {
      unsigned high=row->status_hex[i]<='9'?row->status_hex[i]-'0':row->status_hex[i]-'a'+10;
      unsigned low=row->status_hex[i+1]<='9'?row->status_hex[i+1]-'0':row->status_hex[i+1]-'a'+10;
      unsigned byte=(high<<4)|low;
      if(byte==10 && digits && !newline){newline=1;continue;}
      if(newline || byte<'0' || byte>'9' || digits>=5){error=EINVAL;break;}
      value=value*10+byte-'0';digits++;
    }
    if(!error && (!digits || !br_wait_value(value)))error=EINVAL;
    if(!error)row->status_value=(int)value;
  }
  close(fd);row->status_error=error;bo_error(row,"status",error,NULL);
}
/* The unknown-ending marker is adoption evidence, not a terminal receipt: a
   valid marker refines the unqualified outcome to an explicit recorded
   unknown ending. Absence is neutral; a malformed marker fails the row. */
static void bo_marker(BrObservation *row) {
  row->unknown_ending=0;row->unknown_error=ENOENT;
  int fd=bo_open(row,"unknown-ending");
  if(fd<0){row->unknown_error=errno;return;}
  struct stat st;char text[8];int error=0;
  if(fstat(fd,&st))error=errno;
  else if(!S_ISREG(st.st_mode) || st.st_size!=8)error=EINVAL;
  else error=br_read_all(fd,text,sizeof(text));
  if(!error && memcmp(text,"unknown\n",8))error=EINVAL;
  close(fd);
  if(error){row->unknown_error=error;bo_error(row,"marker",error,"unknown-ending marker is not the recorded unknown bytes");return;}
  row->unknown_error=0;row->unknown_ending=1;
}
static void bo_probe(BrObservationCall *call,BrObservation *row) {
  row->errors=sqlite3_str_new(NULL);
  row->directory_fd=open(row->column[BO_DIRECTORY],O_RDONLY|O_DIRECTORY|O_CLOEXEC|O_NOFOLLOW);
  row->directory_error=row->directory_fd<0?errno:0;
  if(!row->directory_error && fstat(row->directory_fd,&row->directory_stat))row->directory_error=errno;
  bo_error(row,"directory",row->directory_error,NULL);
  bo_admission(call,row);bo_error(row,"admission",row->admission_error,NULL);
  if(row->guard_error && row->guard_error!=ENOENT)bo_error(row,"admission",row->guard_error,NULL);
  if(!row->admission_error && row->guard_mismatch)
    bo_error(row,"admission",ESTALE,"session guard differs from admitting guard");
  if(!row->admission_error && !row->admission_tuple)
    bo_error(row,"admission",ESTALE,"admission identity differs from held database or directory");
  row->manifest_error=bo_manifest_schema(row,&row->manifest_digest);bo_error(row,"manifest",row->manifest_error,NULL);
  /* No file named bootstrap exists for ordinary attempts; managed context
     keeps bootstrap.json elsewhere. Absence is accepted without an error while
     any present file is digested for the final stability check. */
  row->bootstrap_error=bo_digest(row,"bootstrap",&row->bootstrap_digest);
  if(row->bootstrap_error!=ENOENT)bo_error(row,"bootstrap",row->bootstrap_error,NULL);
  row->lifecycle_error=bo_fixed(row,"lifecycle",&row->lifecycle,sizeof(row->lifecycle));
  if(!row->lifecycle_error && (memcmp(row->lifecycle.magic,BR_LIFECYCLE_MAGIC,8) ||
     row->lifecycle.schema!=1 || row->lifecycle.check!=br_lifecycle_check(&row->lifecycle) ||
     row->lifecycle.expected_set>1 || row->lifecycle.observer_ready>1 ||
     row->lifecycle.latched>1 || row->lifecycle.cancelled>1))row->lifecycle_error=EINVAL;
  bo_error(row,"lifecycle",row->lifecycle_error,NULL);
  bo_native(row);bo_status(row);bo_marker(row);

  struct stat info;int fd=bo_open(row,"stdout");row->spool_error=fd<0?errno:0;
  if(fd>=0) {
    if(fstat(fd,&info))row->spool_error=errno;else row->spool_bytes=(uint64_t)info.st_size;
    /* Checkpoint validation is withheld until its complete native binding is available. */
    row->checkpoint_error=ENODATA;close(fd);
  } else row->checkpoint_error=row->spool_error;
  bo_error(row,"spool",row->spool_error,NULL);
  fd=bo_open(row,"control");row->control_error=fd<0?errno:0;
  if(fd>=0){row->control_present=1;close(fd);}
  if(row->control_error && row->control_error!=ENOENT)bo_error(row,"control",row->control_error,NULL);
  row->owner_error=bo_owner_query(&call->database_stat,row->column[BO_DIRECTORY],&row->owner,&row->job,&row->owner_birth,&row->owner_birth_set,&row->owner_birth_monitor,&row->owner_birth_legacy,&row->owner_answered,&row->job_registered);
  bo_error(row,"owner",row->owner_error,NULL);
  /* The keeper-recorded birth joins the retained birth file to this
     session's invocation: a substituted file (or a birth deleted after the
     spawn) contradicts the answering job's own record and withholds
     acceptance, while sampled facts stay reported. */
  if(row->owner_birth_set && row->job_registered &&
     (row->birth_error || row->saved.pid!=row->owner_birth.pid ||
      row->saved.first!=row->owner_birth.first || row->saved.second!=row->owner_birth.second))
    bo_error(row,"binding",ESTALE,"owner-held birth differs from retained birth");
  row->status_conflict=(!row->status_error && !strcmp(row->native_state,"alive")) ||
    (!row->status_error && row->job_registered && row->job.status_known && row->job.status!=row->status_value);
}
/* Admission binds the actual opened SQLite main file to the independently held
   descriptor, mirroring the source-owned binding order: VFS identity, the
   opened name, a move check, realpath and stat, a second move check, then
   the held-descriptor comparison. URI names are refused outright. */
static int bo_database_admit(BrObservationCall *call) {
  if(!strncmp(call->database,"file:",5)){bo_fail(call,EINVAL,0,"database URI paths are not admitted");return EINVAL;}
  sqlite3_vfs *vfs=sqlite3_vfs_find(NULL);
  const char *filename=sqlite3_db_filename(call->db,"main");
  if(!filename || !*filename || !strcmp(filename,":memory:")){bo_fail(call,EINVAL,0,"database has no opened main file");return EINVAL;}
  char *vfs_name=NULL;
  int code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_VFSNAME,&vfs_name);
  if(code!=SQLITE_OK || !vfs_name || !vfs || strcmp(vfs->zName,vfs_name)) {
    sqlite3_free(vfs_name);bo_fail(call,EIO,0,"database VFS is not the default VFS");return EIO;
  }
  sqlite3_free(vfs_name);
  int moved=-1;
  code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_HAS_MOVED,&moved);
  if(code!=SQLITE_OK || moved!=0){bo_fail(call,ESTALE,0,"database move detection unavailable or the file moved during open");return ESTALE;}
  char *resolved=realpath(filename,NULL);
  if(!resolved){int error=errno;bo_fail(call,error,0,strerror(error));return error;}
  struct stat info;
  if(stat(resolved,&info)){int error=errno;bo_fail(call,error,0,strerror(error));free(resolved);return error;}
  if(!S_ISREG(info.st_mode)){bo_fail(call,EINVAL,0,"opened database file is not a regular file");free(resolved);return EINVAL;}
  if(!info.st_dev || !info.st_ino){bo_fail(call,EINVAL,0,"opened database file has no device identity");free(resolved);return EINVAL;}
  moved=-1;
  code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_HAS_MOVED,&moved);
  if(code!=SQLITE_OK || moved!=0){bo_fail(call,ESTALE,0,"database file moved during admission");free(resolved);return ESTALE;}
  if(!bo_same_stat(info,call->database_stat)){bo_fail(call,ESTALE,0,"opened database file differs from the held descriptor");free(resolved);return ESTALE;}
  free(resolved);return SQLITE_OK;
}
static int bo_database_current(BrObservationCall *call) {
  struct stat held,path;int moved=0;
  if(fstat(call->database_fd,&held) || stat(call->database,&path))return 0;
  int rc=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_HAS_MOVED,&moved);
  return rc==SQLITE_OK && !moved && bo_same_stat(held,call->database_stat) && bo_same_stat(path,held);
}
static void bo_finalize(BrObservationCall *call,BrObservation *row,int final_error,const char *final_text) {
  struct stat held,path;
  int same=row->directory_fd>=0 && !fstat(row->directory_fd,&held) &&
    !stat(row->column[BO_DIRECTORY],&path) && bo_same_stat(held,path) && bo_same_stat(held,row->directory_stat);
  BrBirth birth={0};BrAdmission admission={0};BrLifecycle lifecycle={0};uint64_t digest=0;
  row->files_final=same && bo_fixed(row,"native.birth",&birth,sizeof(birth))==row->birth_error;
  if(!row->birth_error)row->files_final=row->files_final && !memcmp(&birth,&row->saved,sizeof(birth));
  /* Every retained file is re-read unconditionally so a file that appears,
     disappears, or changes between probe and projection fails shut. The
     admission and lifecycle images come whole from their files, so a memcmp is
     stable; struct stat padding is never compared, only its identity fields. */
  int manifest_error=bo_manifest_schema(row,&digest);
  row->files_final=row->files_final && manifest_error==row->manifest_error &&
    (manifest_error || digest==row->manifest_digest);
  int bootstrap_error=bo_digest(row,"bootstrap",&digest);
  row->files_final=row->files_final && bootstrap_error==row->bootstrap_error &&
    (bootstrap_error || digest==row->bootstrap_digest);
  int lifecycle_error=bo_fixed(row,"lifecycle",&lifecycle,sizeof(lifecycle));
  row->files_final=row->files_final && lifecycle_error==row->lifecycle_error &&
    (lifecycle_error || !memcmp(&lifecycle,&row->lifecycle,sizeof(lifecycle)));
  int status_error=bo_digest(row,"status",&digest);
  row->files_final=row->files_final && status_error==row->status_digest_error &&
    (status_error || digest==row->status_digest);
  /* Bytes alone do not rebind the receipt: when the probe read it, the same
     device, inode and mode must still hold, or a substituted file fails shut
     even when its bytes happen to digest equally. */
  if(!row->status_error) {
    int identity_error=bo_status_identity(row);
    row->files_final=row->files_final && !identity_error;
  }
  /* The keeper pid record must still read byte-identical when the probe
     accepted one; a record the probe could not accept must still be present
     rather than silently repaired or removed. */
  if(row->pid_length) {
    int pid_error=bo_pid_recheck(row);
    row->files_final=row->files_final && !pid_error;
  } else if(row->pid_error!=ENOENT) {
    int fd=bo_open(row,"native.pid");
    int present=fd>=0;if(fd>=0)close(fd);
    row->files_final=row->files_final && present;
  }
  /* The marker must still read byte-identical when the probe accepted one;
     a marker that appears, disappears or changes between probe and
     projection fails shut like every other retained file. */
  int marker_fd=bo_open(row,"unknown-ending");
  int marker_error=marker_fd<0?errno:0;
  if(!marker_error) {
    struct stat marker_st;char marker_text[8];
    if(fstat(marker_fd,&marker_st))marker_error=errno;
    else if(!S_ISREG(marker_st.st_mode) || marker_st.st_size!=8)marker_error=EINVAL;
    else marker_error=br_read_all(marker_fd,marker_text,sizeof(marker_text));
    if(!marker_error && memcmp(marker_text,"unknown\n",8))marker_error=EINVAL;
    close(marker_fd);
  }
  row->files_final=row->files_final && marker_error==row->unknown_error;
  /* Re-read admission including its recorded path, checksum and session guard. */
  admission=row->admission;int old_error=row->admission_error,old_match=row->admission_match,old_tuple=row->admission_tuple;
  int old_found=row->guard_found,old_guard_error=row->guard_error,old_guard_match=row->guard_match,old_guard_mismatch=row->guard_mismatch;
  uint64_t old_guard_device=(uint64_t)row->guard_stat.st_dev,old_guard_inode=(uint64_t)row->guard_stat.st_ino;
  bo_admission(call,row);
  int guard_same=row->guard_found==old_found && row->guard_error==old_guard_error &&
    row->guard_match==old_guard_match && row->guard_mismatch==old_guard_mismatch &&
    (!row->guard_found || ((uint64_t)row->guard_stat.st_dev==old_guard_device && (uint64_t)row->guard_stat.st_ino==old_guard_inode));
  row->files_final=row->files_final && guard_same && row->admission_error==old_error && row->admission_match==old_match &&
    row->admission_tuple==old_tuple && (old_error || !memcmp(&admission,&row->admission,sizeof(admission)));
  if(!same && !row->directory_error)bo_error(row,"directory-final",ESTALE,"directory path changed during observation");
  if(same && !row->files_final)bo_error(row,"binding-final",ESTALE,"retained identity changed during observation");
  BrOwnerRecord owner={0};BrOwnerState job={0};BrBirth final_birth={0};int final_birth_set=0,final_birth_monitor=0,final_birth_legacy=0;
  int answered=0,registered=0;
  int error=bo_owner_query(&call->database_stat,row->column[BO_DIRECTORY],&owner,&job,&final_birth,&final_birth_set,&final_birth_monitor,&final_birth_legacy,&answered,&registered);
  row->owner_final=error==row->owner_error && answered==row->owner_answered && registered==row->job_registered;
  if(answered)row->owner_final=row->owner_final && owner.token==row->owner.token && owner.epoch==row->owner.epoch;
  if(registered)row->owner_final=row->owner_final && final_birth_set==row->owner_birth_set && final_birth_monitor==row->owner_birth_monitor &&
    final_birth_legacy==row->owner_birth_legacy &&
    (!final_birth_set || (final_birth.pid==row->owner_birth.pid && final_birth.first==row->owner_birth.first && final_birth.second==row->owner_birth.second));
  /* The final comparison covers the full answering state, not just identity:
     a changed terminal wait value, readiness, observer presence or release
     flag during observation fails shut. Counters that legitimately advance
     (spool bytes, checkpoint offset, job attempts) are not identity. */
  if(registered)row->owner_final=row->owner_final && job.attempt==row->job.attempt && job.generation==row->job.generation &&
    job.status==row->job.status && job.status_known==row->job.status_known && job.observing==row->job.observing &&
    job.reserved==row->job.reserved;
  if(!row->owner_final)bo_error(row,"owner-final",ESTALE,"owner or job incarnation changed during observation");
  /* An allocation loss during final revalidation is a whole-call failure,
     never a per-row mismatch: the rechecked bytes cannot be trusted, and a
     later successful envelope must not mask the loss. The fatal scan after
     the finalize loop refuses the command. */
  if(manifest_error==ENOMEM || bootstrap_error==ENOMEM || lifecycle_error==ENOMEM ||
     status_error==ENOMEM || row->admission_error==ENOMEM || error==ENOMEM)row->fatal=1;
  if(final_error)bo_error_sqlite(row,"final-row",final_error,final_text);
  else if(!row->final_row)bo_error(row,"final-row",ESTALE,"session or execution changed during observation");
  if(!call->database_match)bo_error(row,"database-final",ESTALE,"physical database binding changed during observation");
}
/* Birth numbers use only numeric appends, which the envelope's final builder
   error check covers; only string escaping needs per-call refusal. */
static void bo_birth_json(sqlite3_str *out,BrBirth birth,int error) {
  if(error){sqlite3_str_appendall(out,"null");return;}
  sqlite3_str_appendf(out,"{\"pid\":\"%d\",\"first\":",birth.pid);bo_u64(out,birth.first);
  sqlite3_str_appendall(out,",\"second\":");bo_u64(out,birth.second);sqlite3_str_appendall(out,"}");
}
/* Refuses the envelope on allocation failure: releases the partial builder
   so a failed escape neither leaks nor emits truncated JSON. */
static char *bo_refuse(sqlite3_str *out) {
  if(out)sqlite3_free(sqlite3_str_finish(out));return NULL;
}
static char *bo_envelope(BrObservationCall *call,BrObservation *row) {
  if(row->errors_broken || (row->errors && sqlite3_str_errcode(row->errors)))return NULL;
  sqlite3_str *out=sqlite3_str_new(NULL);
  /* Full identity acceptance additionally requires the manifest schema, the
     lifecycle authority, and the keeper pid record: without them the
     generation claim stays unqualified. A cancelled lifecycle never runs, so
     it accepts nothing; an unlatched lifecycle accepts only the not-started
     shape with no birth claimed. A birth whose pid disagrees with the
     keeper-recorded pid names a different invocation. An absent bootstrap
     file is ordinary and stays neutral. Any final-stage failure clears every
     acceptance flag even when a partial final snapshot compared equal. */
  /* The writer latches only with observer_ready set, so a latched record
     without it is structurally impossible and accepts nothing. The sealed
     bootstrap preimage behind the expected digest stays coordinator-held
     and is never retained in the attempt directory, so the observer cannot
     recompute it: expected/grant digests are coherence-checked, never
     re-derived. */
  int authority_ok=!row->lifecycle.cancelled &&
    ((row->lifecycle.latched && row->lifecycle.observer_ready) || (!row->lifecycle.latched && row->birth_error==ENOENT));
  /* The invocation join needs the witness itself, not its vacuous absence:
     a matching spawn-held owner birth proves the sampled process is this
     job's child. A monitor-adopted birth re-reads retained files and is a
     useful independent witness, but it is not spawn evidence; a legacy
     wide reply is older-protocol evidence with the same limit. Either still
     yields sampled facts and genuine owner-held waits as independent facts
     beside explicit unavailable links, while the accepted generation and
     status claims are withheld. An old or absent owner can never supply the
     witness, so those attempts expose sampled state, raw waits and
     uncertainty but no accepted generation. */
  int invocation_bound=row->owner_birth_set && !row->owner_birth_monitor && !row->owner_birth_legacy &&
    row->job_registered && !row->birth_error &&
    row->saved.pid==row->owner_birth.pid &&
    row->saved.first==row->owner_birth.first && row->saved.second==row->owner_birth.second;
  int birth_owner_ok=!row->owner_birth_set || !row->job_registered ||
    (!row->birth_error && row->saved.pid==row->owner_birth.pid &&
     row->saved.first==row->owner_birth.first && row->saved.second==row->owner_birth.second);
  int structural=!call->final_error && call->database_match && row->final_row && row->files_final && row->admission_match && !row->admission_error &&
    !row->manifest_error && !row->lifecycle_error && authority_ok && row->pid_match>=0 && birth_owner_ok;
  /* A verifiable never-launched shape needs no invocation witness: an
     unlatched lifecycle with no birth record and no registered job is an
     absence claim, not an attribution of work to a process. Every
     positive generation claim still needs the witness. */
  int never_launched=!row->lifecycle.latched && row->birth_error==ENOENT && !row->job_registered;
  /* Accepted generation uses the final owner witness, not an earlier reply
     beside a later contradiction: a changed or lost owner/job at the final
     recheck withholds acceptance even when the probe-time birth matched. */
  int bound=structural && invocation_bound && row->owner_final && !row->owner_error;
  int accepted=bound || (structural && never_launched);
  int owner_bound=bound && row->owner_final && !row->owner_error && row->job_registered;
  /* A status file the keeper wrote is exclusive-created read-only. Parsed
     bytes in any other mode stay raw facts. Mode alone never proves who
     wrote the bytes, so a file receipt additionally needs the answering
     owner to retain the same wait value: a syntactically valid stable file
     beside a silent or absent owner stays an unqualified outcome, never a
     known receipt. */
  int mode_ok=(row->status_mode&0777)==0400;
  int ended=!strcmp(row->native_state,"ended");
  int file_ok=bound && invocation_bound && mode_ok && !row->birth_error && !row->status_error && ended && !row->status_conflict;
  int owner_ok=owner_bound && !row->birth_error && row->job.status_known && br_wait_value((unsigned)row->job.status) &&
    ended && !row->status_conflict;
  int known=!row->status_conflict && owner_ok && ((file_ok && row->job.status==row->status_value) || !file_ok);
  int value=row->job.status;
  sqlite3_str_appendall(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":");
  sqlite3_str_appendall(out,row->column[BO_RECORDED]);
  sqlite3_str_appendall(out,",\"binding\":{\"database\":{\"comparison\":");if(bo_string(out,call->database_match?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"device\":");bo_u64(out,(uint64_t)call->database_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");bo_u64(out,(uint64_t)call->database_stat.st_ino);
  sqlite3_str_appendall(out,"},\"directory\":{\"comparison\":");if(bo_string(out,row->directory_error?"unavailable":row->files_final?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"device\":");if(row->directory_error)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->directory_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");if(row->directory_error)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->directory_stat.st_ino);
  sqlite3_str_appendall(out,"},\"admission\":{\"comparison\":");if(bo_string(out,row->admission_error?"unavailable":row->admission_match?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"schema\":");if(row->admission_error)sqlite3_str_appendall(out,"null");else sqlite3_str_appendf(out,"%u",row->admission.schema);
  sqlite3_str_appendall(out,",\"checksum\":");if(row->admission_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->admission.check);
  const char *guard_cmp="unavailable";
  if(!row->admission_error && row->admission.guard_inode && !row->guard_error && row->guard_found)
    guard_cmp=row->guard_match?"matched":"mismatched";
  sqlite3_str_appendall(out,",\"sessionGuard\":{\"comparison\":");if(bo_string(out,guard_cmp))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"device\":");if(!row->guard_found)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->guard_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");if(!row->guard_found)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->guard_stat.st_ino);
  sqlite3_str_appendall(out,",\"recordedInode\":");if(row->admission_error || !row->admission.guard_inode)sqlite3_str_appendall(out,"null");else bo_u64(out,row->admission.guard_inode);
  sqlite3_str_appendall(out,"}");
  /* Cross-domain links the retained schema cannot prove stay explicit. The
     manifest holds the admitted argv but no recorded argv witness links it to
     the native UUID; the lifecycle expected digest keeps no preimage for the
     observer to recompute; no retained witness names the keeper process
     itself. The saved birth is checked against the keeper-recorded pid from
     the same spawn, the lifecycle must authorize the claimed shape, and a
     file receipt needs the answering owner's matching retained wait value:
     those checks gate acceptance above, while the links below stay marked
     for the bindings no source-owned witness supplies. */
  sqlite3_str_appendall(out,",\"links\":{\"manifestArgvToNative\":\"unavailable\",\"lifecycleExpectedToAdmission\":\"unavailable\",\"birthToSession\":\"unavailable\",\"keeperToBirth\":\"unavailable\",\"statusFileToNative\":\"unavailable\"}");
  sqlite3_str_appendall(out,"},\"manifestDigest\":");if(row->manifest_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->manifest_digest);
  sqlite3_str_appendall(out,",\"bootstrapDigest\":");if(row->bootstrap_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->bootstrap_digest);
  sqlite3_str_appendall(out,",\"digestEncoding\":\"fnv1a64-decimal\",\"finalRow\":");if(bo_string(out,row->final_row?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"retainedFiles\":");if(bo_string(out,row->directory_error?"unavailable":row->files_final?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"ownerIncarnation\":");if(bo_string(out,row->owner_answered?(row->owner_final?"matched":"mismatched"):"unavailable"))return bo_refuse(out);
  sqlite3_str_appendall(out,"},\"nativeGeneration\":{\"state\":");if(bo_string(out,accepted?row->native_state:"unknown"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"sampledState\":");if(bo_string(out,row->native_state))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"savedBirth\":");bo_birth_json(out,row->saved,row->birth_error);
  sqlite3_str_appendall(out,",\"sampledBirth\":");bo_birth_json(out,row->current,row->birth_error?row->birth_error:row->current_error);
  sqlite3_str_appendall(out,",\"comparison\":");if(bo_string(out,row->birth_match==1?"matched":row->birth_match==-1?"mismatched":"unavailable"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"lifetimeRegistration\":");if(bo_string(out,row->registration))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"readiness\":");if(bo_string(out,row->readiness))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"source\":\"retained-birth-and-kernel-lifetime\"},\"custody\":{\"ownerQuery\":");
  if(bo_string(out,row->owner_answered?(row->owner_error?"failed":"answered"):row->owner_error==EINVAL?"malformed":row->owner_error==ENOENT || row->owner_error==ECONNREFUSED?"absent":"failed"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"job\":");if(bo_string(out,row->owner_answered && !row->owner_error?(row->job_registered?"registered":"missing"):"unknown"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"ownerToken\":");if(row->owner_answered)bo_u64(out,row->owner.token);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"ownerEpoch\":");if(row->owner_answered)bo_u64(out,row->owner.epoch);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"jobAttempt\":");if(row->job_registered)bo_u64(out,row->job.attempt);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"jobGeneration\":");if(row->job_registered)bo_u64(out,row->job.generation);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"ownerBirthSource\":");if(bo_string(out,row->owner_birth_set?(row->owner_birth_legacy?"legacy":row->owner_birth_monitor?"monitor":"spawn"):NULL))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"keeperLiveness\":");if(bo_string(out,owner_bound?"answered":"unknown"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"controlFile\":");if(bo_string(out,row->control_present?"present":row->control_error==ENOENT?"absent":"unavailable"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"observer\":");if(bo_string(out,owner_bound?(row->job.observing?"present":"absent"):"unknown"))return bo_refuse(out);
  int version=owner_bound && (row->job.reserved&0x80000000u);
  /* The owner declares its terminal receipt unobtainable (for example its
     retained recorder never persisted one). That explicit signal is a fact,
     not an observation failure, so it rides beside the file outcome rather
     than replacing it. */
  int unavailable=owner_bound && (row->job.reserved&8u);
  sqlite3_str_appendall(out,",\"observerReadiness\":");if(bo_string(out,version?(row->job.reserved&4u?"ready":"not-ready"):"unknown"))return bo_refuse(out);
  /* Release is the witnessed owner-release fact. Drain needs actual stream
     evidence, which no retained witness currently supplies: a living program
     can close its streams, and a descendant can retain streams the leader
     drops. The owner release path only proves the guard closed, never
     stdout/stderr EOF, so drain stays unknown beside the release fact until
     a real stream/EOF witness exists. */
  int released=version && (row->job.reserved&2u);
  sqlite3_str_appendall(out,",\"release\":");if(bo_string(out,version?(released?"complete":"pending"):"unknown"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"releaseSource\":");if(bo_string(out,version?"owner-release-protocol":NULL))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"drain\":\"unknown\",\"drainSource\":null");
  sqlite3_str_appendall(out,",\"ownerStatusUnavailable\":");if(!owner_bound)sqlite3_str_appendall(out,"null");else sqlite3_str_appendall(out,unavailable?"true":"false");
  sqlite3_str_appendall(out,",\"spoolBytes\":");if(row->spool_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->spool_bytes);
  sqlite3_str_appendall(out,",\"ownerSpoolBytes\":");if(row->job_registered)bo_u64(out,row->job.spool_bytes);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"checkpointOffset\":null,\"checkpointQualification\":\"unavailable\"},\"retainedStatus\":{\"known\":");
  sqlite3_str_appendall(out,known?"true":"false");
  sqlite3_str_appendall(out,",\"outcome\":");if(bo_string(out,row->status_conflict?"conflicting":known?"known":row->unknown_ending?"unknown-ending":!row->status_error&&ended&&bound?"unqualified":row->status_error==EINVAL?"malformed":row->status_error==ENOENT?"absent":row->status_error?"unreadable":"unqualified"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"source\":");if(bo_string(out,known?(file_ok?"file-and-owner":"owner"):NULL))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"rawWait\":");if(known)sqlite3_str_appendf(out,"%d",value);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"exitCode\":");if(known && WIFEXITED(value))sqlite3_str_appendf(out,"%d",WEXITSTATUS(value));else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"signal\":");if(known && WIFSIGNALED(value))sqlite3_str_appendf(out,"%d",WTERMSIG(value));else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"coreDumped\":");if(known && WIFSIGNALED(value))sqlite3_str_appendall(out,(value&128)?"true":"false");else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"fileBytesHex\":");if(bo_string(out,row->status_hex))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"fileRawWait\":");if(!row->status_error)sqlite3_str_appendf(out,"%d",row->status_value);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"ownerRawWait\":");if(row->job_registered && row->job.status_known)sqlite3_str_appendf(out,"%d",row->job.status);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"generationBinding\":");if(bo_string(out,bound && invocation_bound?"matched":"unavailable"))return bo_refuse(out);
  sqlite3_str_appendall(out,"},\"errors\":[");sqlite3_str_appendall(out,sqlite3_str_value(row->errors)?sqlite3_str_value(row->errors):"");
  sqlite3_str_appendall(out,"]}");
  /* An allocation failure anywhere above refuses the envelope rather than
     emitting nulls that would read as unavailable evidence. */
  if(!out || sqlite3_str_errcode(out)!=SQLITE_OK)return bo_refuse(out);
  return sqlite3_str_finish(out);
}
/* A tuple the projection sees but the snapshot never captured arrived after
   the snapshot and has no probed observation. It keeps every observation
   group with unavailable bindings and an explicit snapshot error, never with
   a guess and never with pruned groups. The owner was never queried for
   this tuple, so ownerQuery stays unknown beside the error. */
static char *bo_fresh_envelope(BrObservationCall *call) {
  sqlite3_str *out=sqlite3_str_new(NULL);
  sqlite3_str_appendall(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":null,\"binding\":{\"database\":{\"comparison\":");
  if(bo_string(out,call->database_match?"matched":"mismatched"))return bo_refuse(out);
  sqlite3_str_appendall(out,",\"device\":");bo_u64(out,(uint64_t)call->database_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");bo_u64(out,(uint64_t)call->database_stat.st_ino);
  sqlite3_str_appendall(out,"},\"directory\":{\"comparison\":\"unavailable\",\"device\":null,\"inode\":null},\"admission\":{\"comparison\":\"unavailable\",\"schema\":null,\"checksum\":null,\"sessionGuard\":{\"comparison\":\"unavailable\",\"device\":null,\"inode\":null,\"recordedInode\":null},\"links\":{\"manifestArgvToNative\":\"unavailable\",\"lifecycleExpectedToAdmission\":\"unavailable\",\"birthToSession\":\"unavailable\",\"keeperToBirth\":\"unavailable\",\"statusFileToNative\":\"unavailable\"}},\"manifestDigest\":null,\"bootstrapDigest\":null,\"digestEncoding\":\"fnv1a64-decimal\",\"finalRow\":\"mismatched\",\"retainedFiles\":\"unavailable\",\"ownerIncarnation\":\"unavailable\"},\"nativeGeneration\":{\"state\":\"unknown\",\"sampledState\":\"unknown\",\"savedBirth\":null,\"sampledBirth\":null,\"comparison\":\"unavailable\",\"lifetimeRegistration\":\"unavailable\",\"readiness\":\"unavailable\",\"source\":\"retained-birth-and-kernel-lifetime\"},\"custody\":{\"ownerQuery\":\"unknown\",\"job\":\"unknown\",\"ownerToken\":null,\"ownerEpoch\":null,\"jobAttempt\":null,\"jobGeneration\":null,\"ownerBirthSource\":null,\"keeperLiveness\":\"unknown\",\"controlFile\":\"unavailable\",\"observer\":\"unknown\",\"observerReadiness\":\"unknown\",\"release\":\"unknown\",\"releaseSource\":null,\"drain\":\"unknown\",\"drainSource\":null,\"ownerStatusUnavailable\":null,\"spoolBytes\":null,\"ownerSpoolBytes\":null,\"checkpointOffset\":null,\"checkpointQualification\":\"unavailable\"},\"retainedStatus\":{\"known\":false,\"outcome\":\"unqualified\",\"source\":null,\"rawWait\":null,\"exitCode\":null,\"signal\":null,\"coreDumped\":null,\"fileBytesHex\":null,\"fileRawWait\":null,\"ownerRawWait\":null,\"generationBinding\":\"unavailable\"},\"errors\":[{\"stage\":\"snapshot\",\"domain\":\"errno\",\"code\":");
  sqlite3_str_appendf(out,"%d",ESTALE);
  sqlite3_str_appendall(out,",\"text\":\"tuple arrived after the snapshot; no probed observation\",\"source\":\"database\",\"qualification\":\"unavailable\"}]}");
  if(!out || sqlite3_str_errcode(out)!=SQLITE_OK)return bo_refuse(out);
  return sqlite3_str_finish(out);
}
static void bo_function(sqlite3_context *context,int count,sqlite3_value **values) {
  BrObservationCall *call=sqlite3_user_data(context);
  call->database_match=call->database_match && bo_database_current(call);
  /* Rows already emitted accumulate in the builder, so a binding lost
     mid-projection fails the statement before any partial output escapes. */
  if(!call->database_match){sqlite3_result_error(context,"physical database binding changed during observation",-1);return;}
  if(count!=2){sqlite3_result_error(context,"observation needs session and attempt",-1);return;}
  const char *session=(const char *)sqlite3_value_text(values[0]);
  const char *attempt=(const char *)sqlite3_value_text(values[1]);
  BrObservation *found=NULL;
  for(BrObservation *row=call->rows;row;row=row->next) {
    if(session && attempt && !strcmp(session,row->column[BO_SESSION]) && !strcmp(attempt,row->column[BO_ATTEMPT])) {
      if(found){sqlite3_result_error(context,"duplicate observation tuple",-1);return;}
      found=row;
    }
  }
  char *json=found?(found->projected=1,bo_envelope(call,found)):bo_fresh_envelope(call);
  if(!json)sqlite3_result_error_nomem(context);
  else sqlite3_result_text(context,json,-1,sqlite3_free);
}
/* The scoped view calls this when its in-connection admission, membership or
   exact-set check fails. Failing the statement here discloses nothing: the
   projection emits no rows and the command reports the denial instead. */
static void bo_denied(sqlite3_context *context,int count,sqlite3_value **values) {
  (void)count;(void)values;sqlite3_result_error(context,"scope_admission_denied",-1);
}
/* Mirrors the ordinary read busy handler: wait ten milliseconds per attempt and
   keep waiting while another connection holds the lock. */
static int bo_busy_wait(void *context,int count) {
  (void)context;(void)count;sqlite3_sleep(10);return 1;
}
static int bo_encoding_admit(BrObservationCall *call) {
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,"PRAGMA encoding;",&stmt);
  if(code==SQLITE_OK)code=sqlite3_step(stmt);
  const char *encoding=(code==SQLITE_ROW)?(const char *)sqlite3_column_text(stmt,0):NULL;
  if(code==SQLITE_ROW && encoding && !sqlite3_stricmp(encoding,"UTF-8"))code=SQLITE_DONE;
  else if(code==SQLITE_ROW){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"Database encoding is not UTF-8.");}
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);return code==SQLITE_OK?ended:code;
}
/* The projection and selection builders terminate their single statement with
   a semicolon; exactly one trailing semicolon is admitted, never a second
   statement. */
static int bo_prepare(sqlite3 *db,const char *sql,sqlite3_stmt **stmt) {
  const char *tail=NULL;int code=sqlite3_prepare_v2(db,sql,-1,stmt,&tail);
  if(code!=SQLITE_OK)return code;
  while(tail && (*tail==' ' || *tail=='\n' || *tail=='\r' || *tail=='\t'))tail++;
  if(tail && *tail==';') {
    tail++;
    while(tail && (*tail==' ' || *tail=='\n' || *tail=='\r' || *tail=='\t'))tail++;
  }
  if(!*stmt || !sqlite3_stmt_readonly(*stmt) || (tail && *tail)) {
    sqlite3_finalize(*stmt);*stmt=NULL;return SQLITE_MISUSE;
  }
  return SQLITE_OK;
}
static int bo_snapshot(BrObservationCall *call,int final) {
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,call->selection,&stmt);
  if(code!=SQLITE_OK)return code;
  if(sqlite3_column_count(stmt)!=BO_COLUMNS){sqlite3_finalize(stmt);bo_fail(call,SQLITE_MISMATCH,1,"selection did not return sixteen observation columns");return SQLITE_MISMATCH;}
  while((code=sqlite3_step(stmt))==SQLITE_ROW) {
    if(final) {
      const char *session=(const char *)sqlite3_column_text(stmt,BO_SESSION);
      const char *attempt=(const char *)sqlite3_column_text(stmt,BO_ATTEMPT);
      for(BrObservation *row=call->rows;row;row=row->next) {
        if(!session || !attempt || strcmp(session,row->column[BO_SESSION]) || strcmp(attempt,row->column[BO_ATTEMPT]))continue;
        int same=1;
        for(int i=0;i<BO_COLUMNS;i++) {
          const char *value=(const char *)sqlite3_column_text(stmt,i);
          int length=sqlite3_column_bytes(stmt,i);
          /* memcmp over the full byte count: strcmp alone would stop at an
             embedded NUL and could equate a mutated row. */
          if((value==NULL)!=row->null_column[i])same=0;
          else if(value && (length!=(int)strlen(row->column[i]) || memcmp(value,row->column[i],(size_t)length)))same=0;
        }
        row->final_row=same;
      }
    } else {
      BrObservation *row=calloc(1,sizeof(*row));if(!row){code=SQLITE_NOMEM;break;}
      row->directory_fd=-1;row->next=call->rows;call->rows=row;
      for(int i=0;i<BO_COLUMNS;i++) {
        const char *value=(const char *)sqlite3_column_text(stmt,i);row->null_column[i]=value==NULL;
        int size=sqlite3_column_bytes(stmt,i);
        if(value && memchr(value,0,(size_t)size)){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"recorded text contains NUL");break;}
        if(value && !bo_utf8(value,(size_t)size)){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"recorded text is not valid UTF-8");break;}
        row->column[i]=strdup(value?value:"");
        if(!row->column[i]){code=SQLITE_NOMEM;break;}
      }
      if(code!=SQLITE_ROW)break;
      for(BrObservation *old=row->next;old;old=old->next)
        if(!strcmp(old->column[BO_SESSION],row->column[BO_SESSION]) &&
           !strcmp(old->column[BO_ATTEMPT],row->column[BO_ATTEMPT])){code=SQLITE_CONSTRAINT;bo_fail(call,SQLITE_CONSTRAINT,1,"duplicate session/attempt tuple in selection snapshot");}
      if(code!=SQLITE_ROW)break;
    }
  }
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);return code==SQLITE_OK?ended:code;
}
/* Captures the admitted session identities (disclosed sessions plus the
   reader) in the same snapshot transaction as the execution rows, before
   any physical probe. Seven columns: the rowid incarnation witness plus
   route identity. */
static char *bo_copy_text(const char *value,int length) {
  if(!value)return NULL;
  char *made=malloc((size_t)length+1);if(!made)return NULL;
  memcpy(made,value,(size_t)length);made[length]=0;return made;
}
static void bo_session_free(BoSession *made) {
  if(!made)return;
  free(made->id);free(made->parent);free(made->harness);free(made->model);
  free(made->effort);free(made->native);free(made->endpoint);free(made->workspace);
  free(made->branch);free(made->base);free(made->task);free(made->messages);free(made);
}
/* Databases created before the incarnation witness have no witness table.
   Readers tolerate its absence with the weaker legacy rowid-plus-tuple
   comparison rather than refusing every scoped read on an old database. */
static int bo_witness_missing(BrObservationCall *call,int code) {
  if(code!=SQLITE_ERROR || !call->db)return 0;
  const char *cause=sqlite3_errmsg(call->db);
  return cause && strstr(cause,"no such table: session_incarnations")!=NULL;
}
static int bo_session_snapshot(BrObservationCall *call) {
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,call->sessions_sql,&stmt);
  int legacy=0;
  if(code!=SQLITE_OK && bo_witness_missing(call,code)) {
    sqlite3_finalize(stmt);stmt=NULL;legacy=1;
    code=bo_prepare(call->db,call->legacy_sessions_sql,&stmt);
  }
  if(code!=SQLITE_OK){bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"cannot prepare session capture");return code;}
  if(sqlite3_column_count(stmt)!=(legacy?13:14)){sqlite3_finalize(stmt);bo_fail(call,SQLITE_MISMATCH,1,"session capture did not return the admitted identity columns");return SQLITE_MISMATCH;}
  /* Column 13 is the incarnation witness, null for sessions that predate it;
     the legacy capture omits it and every row takes the legacy path.
     Columns 1-6 carry route identity, 7-10 workspace placement, 11 the
     canonical taskCompletion blob, and 12 the input message metadata array
     (no bodies; body lengths detect replacement). Only the parent may be
     null; every other text column must be valid UTF-8. */
  while((code=sqlite3_step(stmt))==SQLITE_ROW) {
    BoSession *made=calloc(1,sizeof(*made));
    if(!made){code=SQLITE_NOMEM;break;}
    made->rowid=sqlite3_column_int64(stmt,0);
    if(!legacy && sqlite3_column_type(stmt,13)!=SQLITE_NULL) {
      made->incarnation=sqlite3_column_int64(stmt,13);
      made->incarnation_set=1;
    }
    const char *field[12];int size[12];int bad=0;
    for(int i=0;i<12;i++) {
      field[i]=(const char *)sqlite3_column_text(stmt,i+1);size[i]=sqlite3_column_bytes(stmt,i+1);
      if(field[i] && (memchr(field[i],0,(size_t)size[i]) || !bo_utf8(field[i],(size_t)size[i])))bad=1;
    }
    for(int i=0;i<12;i++)if(i!=1 && !field[i])bad=1;
    if(bad){bo_fail(call,SQLITE_MISMATCH,1,"session capture identity is not valid UTF-8 text");bo_session_free(made);code=SQLITE_MISMATCH;break;}
    made->id=bo_copy_text(field[0],size[0]);
    made->parent=bo_copy_text(field[1],size[1]);
    made->harness=bo_copy_text(field[2],size[2]);
    made->model=bo_copy_text(field[3],size[3]);
    made->effort=bo_copy_text(field[4],size[4]);
    made->native=bo_copy_text(field[5],size[5]);
    made->endpoint=bo_copy_text(field[6],size[6]);
    made->workspace=bo_copy_text(field[7],size[7]);
    made->branch=bo_copy_text(field[8],size[8]);
    made->base=bo_copy_text(field[9],size[9]);
    made->task=bo_copy_text(field[10],size[10]);
    made->messages=bo_copy_text(field[11],size[11]);
    if(!made->id || (field[1] && !made->parent) || !made->harness || !made->model || !made->effort || !made->native ||
       !made->endpoint || !made->workspace || !made->branch || !made->base || !made->task || !made->messages) {
      bo_session_free(made);code=SQLITE_NOMEM;break;
    }
    for(int i=0;i<12;i++)made->size[i]=size[i];
    for(BoSession *old=call->sessions;old;old=old->next)
      if(!strcmp(old->id,made->id)){bo_fail(call,SQLITE_CONSTRAINT,1,"duplicate session in admitted session capture");bo_session_free(made);code=SQLITE_CONSTRAINT;break;}
    if(code!=SQLITE_ROW)break;
    made->next=call->sessions;call->sessions=made;
  }
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);return code==SQLITE_OK?ended:code;
}
/* memcmp over the full byte count: strcmp alone would stop at an embedded
   NUL and could equate a mutated row. */
static int bo_same_text(const char *a,int alen,const char *b,int blen) {
  if(!a || !b)return a==b;
  return alen==blen && !memcmp(a,b,(size_t)alen);
}
/* Re-validates one captured session against the current database state:
   SQLITE_OK when the row still matches, ESTALE (errno domain) when the
   session left the admitted scope, changed, or the database binding moved,
   or the underlying prepare/bind/step/finalize failure otherwise. Shared by
   the SQL session check and the pre-probe authority recheck, so both
   enforce the same incarnation-plus-tuple comparison. */
static int bo_session_verify_found(BrObservationCall *call,BoSession *found,int *is_sqlite) {
  *is_sqlite=0;
  if(!bo_database_current(call))return ESTALE;
  sqlite3_stmt *stmt=NULL;
  int code=bo_prepare(call->db,call->recheck_sql,&stmt);
  int legacy=0;
  if(code!=SQLITE_OK && bo_witness_missing(call,code)) {
    sqlite3_finalize(stmt);stmt=NULL;legacy=1;
    code=bo_prepare(call->db,call->legacy_recheck_sql,&stmt);
  }
  if(code==SQLITE_OK)code=sqlite3_bind_text(stmt,1,found->id,-1,SQLITE_STATIC);
  if(code==SQLITE_OK)code=sqlite3_step(stmt);
  int match=0;
  if(code==SQLITE_ROW) {
    const char *field[12];int size[12];
    for(int i=0;i<12;i++){field[i]=(const char *)sqlite3_column_text(stmt,i+1);size[i]=sqlite3_column_bytes(stmt,i+1);}
    /* A present witness must compare equal; a session that predates the
       witness falls back to the weaker rowid-plus-tuple comparison, and a
       legacy session recreated after the witness arrived gains a witness
       and therefore mismatches. */
    int now_set=!legacy && sqlite3_column_type(stmt,13)!=SQLITE_NULL;
    long long now=now_set?sqlite3_column_int64(stmt,13):0;
    int incarnation_ok=(found->incarnation_set || now_set)?
      (found->incarnation_set && now_set && found->incarnation==now):
      (sqlite3_column_int64(stmt,0)==found->rowid);
    match=incarnation_ok &&
      bo_same_text(field[0],size[0],found->id,found->size[0]) &&
      bo_same_text(field[1],size[1],found->parent,found->size[1]) &&
      bo_same_text(field[2],size[2],found->harness,found->size[2]) &&
      bo_same_text(field[3],size[3],found->model,found->size[3]) &&
      bo_same_text(field[4],size[4],found->effort,found->size[4]) &&
      bo_same_text(field[5],size[5],found->native,found->size[5]) &&
      bo_same_text(field[6],size[6],found->endpoint,found->size[6]) &&
      bo_same_text(field[7],size[7],found->workspace,found->size[7]) &&
      bo_same_text(field[8],size[8],found->branch,found->size[8]) &&
      bo_same_text(field[9],size[9],found->base,found->size[9]) &&
      bo_same_text(field[10],size[10],found->task,found->size[10]) &&
      bo_same_text(field[11],size[11],found->messages,found->size[11]);
    code=SQLITE_OK;
  } else if(code==SQLITE_DONE) {
    code=ESTALE;
  }
  /* A failed finalize owns the recheck: the compared row cannot be trusted. */
  int ended=sqlite3_finalize(stmt);
  if(code==SQLITE_OK) {
    if(!match)return ESTALE;
    if(ended!=SQLITE_OK){*is_sqlite=1;return ended;}
    return SQLITE_OK;
  }
  if(code!=ESTALE)*is_sqlite=1;
  return code;
}
/* Validates one projected session against its snapshot capture: the row must
   still exist with the same incarnation and route identity. A deletion,
   recreation, reparenting or route change fails the whole statement, so no
   view is disclosed under a stale or replaced scope. The database binding is
   rechecked here too, so a mid-projection replacement fails fast. Exact
   prepare/bind/step/finalize codes travel with the refusal instead of a
   generic SQL function error. */
static void bo_session_check(sqlite3_context *context,int count,sqlite3_value **values) {
  BrObservationCall *call=sqlite3_user_data(context);
  if(count!=1){sqlite3_result_error(context,"session check needs a session id",-1);return;}
  const char *id=(const char *)sqlite3_value_text(values[0]);
  if(!id){sqlite3_result_error(context,"session check needs a session id",-1);return;}
  BoSession *found=NULL;
  for(BoSession *s=call->sessions;s;s=s->next) {
    if(!strcmp(id,s->id)){if(found){sqlite3_result_error_code(context,SQLITE_CONSTRAINT);sqlite3_result_error(context,"duplicate captured session",-1);return;}found=s;}
  }
  if(!found){sqlite3_result_error_code(context,ESTALE);sqlite3_result_error(context,"session left the admitted scope during observation",-1);return;}
  int is_sqlite=0;
  int code=bo_session_verify_found(call,found,&is_sqlite);
  if(code==SQLITE_OK){sqlite3_result_int(context,1);return;}
  sqlite3_result_error_code(context,code);
  if(code==ESTALE)sqlite3_result_error(context,"session identity changed during observation",-1);
  else sqlite3_result_error(context,(call->db && code!=SQLITE_NOMEM)?sqlite3_errmsg(call->db):"cannot recheck session identity",-1);
}
/* The domain travels with the code: errno failures (stale captures, whole
   scope loss) must never be labeled SQLite, and SQLite failures must never
   borrow strerror text. A failed whole final snapshot or a lost database
   binding fails the command even when the projection still renders. */
static int bo_output(BrObservationCall *call,int *is_sqlite) {
  *is_sqlite=call->error_is_sqlite;
  if(call->error_set)return call->error;
  if(!call->database_match){bo_fail(call,ESTALE,0,"physical database binding changed during observation");*is_sqlite=0;return ESTALE;}
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,call->projection,&stmt);
  if(code!=SQLITE_OK){bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"cannot prepare projection");*is_sqlite=1;return code;}
  sqlite3_str *output=sqlite3_str_new(NULL);
  int rows=0;
  while((code=sqlite3_step(stmt))==SQLITE_ROW) {
    int line=0;int columns=sqlite3_column_count(stmt);
    for(int i=0;i<columns;i++) {
      const char *value=(const char *)sqlite3_column_text(stmt,i);int length=sqlite3_column_bytes(stmt,i);
      /* The observation function is total, so a null column is a failure,
         not a skippable absence. */
      if(!value){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"projection returned a null column");break;}
      if(memchr(value,0,(size_t)length)){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"projection returned NUL bytes");break;}
      if(!bo_utf8(value,(size_t)length)){code=SQLITE_MISMATCH;bo_fail(call,SQLITE_MISMATCH,1,"projection returned invalid UTF-8");break;}
      sqlite3_str_append(output,value,length);
      sqlite3_str_appendall(output,i+1==columns?"\n":"\t");
      line=1;
    }
    if(code!=SQLITE_ROW)break;
    rows+=line;
  }
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);if(code==SQLITE_OK)code=ended;
  int broken=!output || sqlite3_str_errcode(output)!=SQLITE_OK;
  char *text=output?sqlite3_str_finish(output):NULL;
  if(broken){sqlite3_free(text);bo_fail(call,SQLITE_NOMEM,1,"out of memory projecting observations");*is_sqlite=1;return SQLITE_NOMEM;}
  if(code!=SQLITE_OK){sqlite3_free(text);bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"projection failed");*is_sqlite=1;return code;}
  /* A captured row the projection no longer covers means the snapshot went
     stale mid-flight. The obsolete captured-output fallback is gone: rows
     cannot be appended outside the single projected object, and silently
     dropping them would hide the scope change. Fail shut instead. */
  for(BrObservation *row=call->rows;row;row=row->next)
    if(!row->projected){sqlite3_free(text);bo_fail(call,ESTALE,0,"captured row was not covered by the projection");*is_sqlite=0;return ESTALE;}
  /* A projection that returns no rows matches the base read behavior: empty
     output, which the CLI reports as no match. Missing rows are not a typed
     success envelope. */
  if(!rows){sqlite3_free(text);sqlite3_free(call->output);call->output=NULL;call->length=0;return SQLITE_OK;}
  sqlite3_free(call->output);call->output=text;
  call->length=text?strlen(text):0;
  if(!text){bo_fail(call,SQLITE_NOMEM,1,"out of memory projecting observations");*is_sqlite=1;return SQLITE_NOMEM;}
  return SQLITE_OK;
}
static void bo_call(IoWork *work) {
  BrObservationCall *call=(BrObservationCall *)work->data;
  bo_stage(call,"admission");
  call->database_fd=open(call->database,O_RDONLY|O_CLOEXEC|O_NONBLOCK);
  if(call->database_fd<0){bo_fail(call,errno,0,strerror(errno));return;}
  if(fstat(call->database_fd,&call->database_stat)){bo_fail(call,errno,0,strerror(errno));return;}
  if(!S_ISREG(call->database_stat.st_mode)){bo_fail(call,EINVAL,0,"database path is not a regular file");return;}
  int code=sqlite3_open_v2(call->database,&call->db,SQLITE_OPEN_READONLY,NULL);
  if(code!=SQLITE_OK){bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"cannot open database read-only");return;}
  /* Keep the established read semantics: wait on briefly locked pages like the
     ordinary read path, and refuse a database whose text encoding is not
     UTF-8 before any observation bytes are emitted. */
  code=sqlite3_busy_handler(call->db,bo_busy_wait,NULL);
  if(code==SQLITE_OK)code=bo_encoding_admit(call);
  if(code!=SQLITE_OK){bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"cannot prepare observation connection");return;}
  code=bo_database_admit(call);
  call->database_match=code==SQLITE_OK;
  if(code!=SQLITE_OK){bo_fail(call,code,0,NULL);return;}
  code=sqlite3_create_function_v2(call->db,"baton_observation",2,SQLITE_UTF8,call,bo_function,NULL,NULL,NULL);
  if(code==SQLITE_OK)code=sqlite3_create_function_v2(call->db,"scope_admission_denied",0,SQLITE_UTF8,NULL,bo_denied,NULL,NULL,NULL);
  if(code==SQLITE_OK)code=sqlite3_create_function_v2(call->db,"baton_session_check",1,SQLITE_UTF8,call,bo_session_check,NULL,NULL,NULL);
  if(code==SQLITE_OK)code=sqlite3_exec(call->db,"BEGIN",NULL,NULL,NULL);
  bo_stage(call,"snapshot");
  if(code==SQLITE_OK)code=bo_snapshot(call,0);
  /* The stage advances only on success, so a snapshot prepare/step/finalize
     failure keeps its true stage instead of the capture label below. */
  /* The admitted session capture shares the single observation transaction,
     which stays open across the physical probes and the final revalidation:
     every statement sees one coherent snapshot, so no probe or body the
     projection discloses postdates the capture. The busy handler makes our
     own reads wait on briefly locked pages; it does not stop a WAL writer
     from committing concurrently, but such commits stay invisible to this
     snapshot. Snapshot consistency is therefore not current authorization:
     the pre-probe recheck below and the final session checks bound the
     authority window, while a commit landing strictly between the final
     projection check and ROLLBACK remains a documented remote-gate limit.
     Probes perform no database writes, so nothing can deadlock against the
     held read transaction. */
  if(code==SQLITE_OK && !call->error_set){bo_stage(call,"capture");code=bo_session_snapshot(call);}
  bo_fatal_scan(call);
  /* First-cause wins: a rollback failure beside an existing primary error is
     dropped, but a rollback failure with no primary error fails the command
     itself rather than vanishing. */
  if(code!=SQLITE_OK || call->error_set){int rb=sqlite3_exec(call->db,"ROLLBACK",NULL,NULL,NULL);if(!call->error_set){if(rb!=SQLITE_OK)bo_fail(call,rb,1,"cannot rollback observation snapshot");else bo_fail(call,code,1,call->db?sqlite3_errmsg(call->db):"cannot start observation snapshot");}return;}
  /* Fresh admitted authority before any physical owner/process/file effect:
     every captured session must still match, or the whole command fails
     with no probe having run under lost authority. */
  bo_stage(call,"authorize");
  for(BoSession *s=call->sessions;s && !call->error_set;s=s->next) {
    int probe_sqlite=0;
    int vcode=bo_session_verify_found(call,s,&probe_sqlite);
    if(vcode==ESTALE)bo_fail(call,ESTALE,0,"admitted session changed before observation probes");
    else if(vcode!=SQLITE_OK)bo_fail(call,vcode,probe_sqlite,NULL);
  }
  if(call->error_set){sqlite3_exec(call->db,"ROLLBACK",NULL,NULL,NULL);return;}
  bo_stage(call,"probe");
  for(BrObservation *row=call->rows;row;row=row->next)bo_probe(call,row);
  bo_fatal_scan(call);
  int final_error=SQLITE_OK;const char *final_text=NULL;
  bo_stage(call,"finalize");
  if(!call->error_set)code=bo_snapshot(call,1);else code=call->error;
  /* A failed whole final snapshot fails the command: per-row envelopes
     report row-level staleness beside their snapshots, but a whole-query
     failure must never masquerade as successful per-row uncertainty. */
  if(code!=SQLITE_OK){final_error=code;final_text=call->detail?call->detail:(call->db?sqlite3_errmsg(call->db):strerror(code));bo_fail(call,code,1,final_text);}
  call->final_error=final_error;
  call->database_match=bo_database_current(call);
  for(BrObservation *row=call->rows;row;row=row->next)bo_finalize(call,row,final_error,final_text);
  bo_stage(call,"projection");
  int output_sqlite=1;
  code=bo_output(call,&output_sqlite);
  bo_fatal_scan(call);
  int close_code=sqlite3_exec(call->db,"ROLLBACK",NULL,NULL,NULL);
  if(code!=SQLITE_OK)bo_fail(call,code,output_sqlite,NULL);
  else if(close_code!=SQLITE_OK)bo_fail(call,close_code,1,call->db?sqlite3_errmsg(call->db):"cannot finish observation transaction");
  /* The connection close is checked too: every statement is finalized above,
     so a failure here is a real cleanup error, reported when nothing else
     already failed the command. bo_free must not close again. */
  int db_code=sqlite3_close(call->db);call->db=NULL;
  if(!call->error && db_code!=SQLITE_OK)bo_fail(call,db_code,1,"cannot close observation connection");
}
static void bo_free(BrObservationCall *call) {
  while(call->rows) {
    BrObservation *row=call->rows;call->rows=row->next;
    for(int i=0;i<BO_COLUMNS;i++)free(row->column[i]);
    if(row->directory_fd>=0)close(row->directory_fd);
    if(row->errors)sqlite3_free(sqlite3_str_finish(row->errors));
    sqlite3_free(row->status_hex);free(row);
  }
  while(call->sessions) {
    BoSession *made=call->sessions;call->sessions=made->next;
    bo_session_free(made);
  }
  if(call->db)sqlite3_close(call->db);
  if(call->database_fd>=0)close(call->database_fd);
  free(call->database);free(call->selection);free(call->sessions_sql);free(call->legacy_sessions_sql);free(call->recheck_sql);free(call->legacy_recheck_sql);free(call->projection);
  sqlite3_free(call->output);free(call->detail);free(call);
}
#ifdef CID_INSTANCE_OBSERVE
static Term baton_instance_observe_pack(Env env,IoWork *work) {
  BrObservationCall *call=(BrObservationCall *)work->data;
  Term result;
  if(call->error) {
    /* A snapshot, projection, output or allocation failure fails the whole
       command: partial envelopes must not masquerade as observations. The
       failure text carries the exact stage, errno/SQLite domain, numeric
       code and cause. The builder is finished exactly once so the pack
       cannot leak it on the error path. */
    sqlite3_str *out=sqlite3_str_new(NULL);
    char *owned=NULL;int hex=0;
    const char *raw=call->detail?call->detail:(call->error_is_sqlite&&call->db?sqlite3_errmsg(call->db):strerror(call->error));
    const char *shown=bo_detail_text(raw,&owned,&hex);
    if(out && shown) {
      sqlite3_str_appendf(out,"observation %s error %d stage %s: %s",call->error_is_sqlite?"sqlite":"errno",call->error,call->fail_stage?call->fail_stage:"admission",shown);
      if(hex)sqlite3_str_appendall(out," (hex-bytes)");
    }
    free(owned);
    char *body=NULL;
    if(out){body=sqlite3_str_finish(out);if(!shown){sqlite3_free(body);body=NULL;}}
    if(!body)result=io_fail(env,ENOMEM,NULL);
    else{result=io_fail(env,(u32)call->error,body);sqlite3_free(body);}
  } else result=io_done(env,io_str(env,call->output?call->output:"",call->length));
  bo_free(call);return result;
}
static Term baton_instance_observe_run(Env env,Term *fields,IoWork *work) {
  BrObservationCall *call=calloc(1,sizeof(*call));if(!call)return io_fail(env,ENOMEM,NULL);
  call->database_fd=-1;
  u64 sizes[7]={0};
  call->database=io_cstr(env,fields[0],&sizes[0]);
  call->selection=io_cstr(env,fields[1],&sizes[1]);
  call->sessions_sql=io_cstr(env,fields[2],&sizes[2]);
  call->legacy_sessions_sql=io_cstr(env,fields[3],&sizes[3]);
  call->recheck_sql=io_cstr(env,fields[4],&sizes[4]);
  call->legacy_recheck_sql=io_cstr(env,fields[5],&sizes[5]);
  call->projection=io_cstr(env,fields[6],&sizes[6]);
  if(!call->database || !call->selection || !call->sessions_sql || !call->legacy_sessions_sql || !call->recheck_sql || !call->legacy_recheck_sql || !call->projection) {bo_free(call);return io_fail(env,ENOMEM,NULL);}
  if(strlen(call->database)!=sizes[0] || strlen(call->selection)!=sizes[1] || strlen(call->sessions_sql)!=sizes[2] || strlen(call->legacy_sessions_sql)!=sizes[3] || strlen(call->recheck_sql)!=sizes[4] || strlen(call->legacy_recheck_sql)!=sizes[5] || strlen(call->projection)!=sizes[6]) {bo_free(call);return io_fail(env,EINVAL,"observation argument contains NUL");}
  /* Mirrors canonical Sql.read argument admission: NUL-free is not enough,
     every argument must be valid UTF-8 before it reaches the engine. */
  if(!bo_utf8(call->database,sizes[0]) || !bo_utf8(call->selection,sizes[1]) || !bo_utf8(call->sessions_sql,sizes[2]) || !bo_utf8(call->legacy_sessions_sql,sizes[3]) || !bo_utf8(call->recheck_sql,sizes[4]) || !bo_utf8(call->legacy_recheck_sql,sizes[5]) || !bo_utf8(call->projection,sizes[6])) {bo_free(call);return io_fail(env,EINVAL,"observation argument is not valid UTF-8");}
  work->data=(char *)call;return io_work(work,bo_call,baton_instance_observe_pack);
}
static void __attribute__((constructor)) baton_instance_observe_use(void) {
  io_eff(CID_INSTANCE_OBSERVE,baton_instance_observe_run,0);
}
#endif
