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
  uint64_t spool_bytes,checkpoint_offset;
  int spool_error,checkpoint_error,control_error,control_present;
  sqlite3_str *errors;
  int error_count,errors_broken,projected;
} BrObservation;
typedef struct {
  char *database,*selection,*projection,*output,*detail;
  size_t length;
  int error,error_is_sqlite,database_fd,database_match,final_error;
  struct stat database_stat;
  sqlite3 *db;
  BrObservation *rows;
} BrObservationCall;

static void bo_string(sqlite3_str *out,const char *value) {
  if(!value){sqlite3_str_appendall(out,"null");return;}
  char *escaped=br_json_escape(value);
  /* An escape allocation failure sticks to the builder; bo_envelope refuses the
     envelope when the builder reports an error instead of emitting null. */
  if(!escaped)return;
  sqlite3_str_appendf(out,"\"%s\"",escaped);free(escaped);
}
/* The first failure cause wins: later stages keep the original exact text
   instead of replacing it with a follow-on error. */
static void bo_note(BrObservationCall *call,const char *text) {
  if(call->detail || !text)return;
  call->detail=strdup(text);
}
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
/* Transient OS error text is sanitized byte-wise with U+FFFD so the envelope
   stays valid JSON; stored facts are validated strictly instead. */
static char *bo_clean_copy(const char *text) {
  size_t length=strlen(text),i=0,n=0;
  for(i=0;i<length;) {
    unsigned char c=(unsigned char)text[i];
    size_t need;
    if(c<0x80)need=0;
    else if(c>=0xC2 && c<=0xDF)need=1;
    else if(c>=0xE0 && c<=0xEF)need=2;
    else if(c>=0xF0 && c<=0xF4)need=3;
    else need=(size_t)-1;
    size_t advance=1;
    if(need!=(size_t)-1) {
      char probe[4];probe[0]=(char)c;size_t k=1;
      while(k<=need && i+k<length && (unsigned char)text[i+k]>=0x80 && (unsigned char)text[i+k]<=0xBF){probe[k]=text[i+k];k++;}
      if(k>need && bo_utf8(probe,need+1))advance=need+1;
    }
    n+=advance==1?3:advance;i+=advance;
  }
  char *clean=malloc(n+1);if(!clean)return NULL;
  n=0;
  for(i=0;i<length;) {
    unsigned char c=(unsigned char)text[i];
    size_t need;
    if(c<0x80)need=0;
    else if(c>=0xC2 && c<=0xDF)need=1;
    else if(c>=0xE0 && c<=0xEF)need=2;
    else if(c>=0xF0 && c<=0xF4)need=3;
    else need=(size_t)-1;
    size_t advance=1;
    if(need!=(size_t)-1) {
      char probe[4];probe[0]=(char)c;size_t k=1;
      while(k<=need && i+k<length && (unsigned char)text[i+k]>=0x80 && (unsigned char)text[i+k]<=0xBF){probe[k]=text[i+k];k++;}
      if(k>need && bo_utf8(probe,need+1))advance=need+1;
    }
    if(advance==1){clean[n++]=(char)0xEF;clean[n++]=(char)0xBF;clean[n++]=(char)0xBD;i++;}
    else {memcpy(clean+n,text+i,advance);n+=advance;i+=advance;}
  }
  clean[n]=0;return clean;
}
static const char *bo_detail_text(const char *text,char **owned) {
  *owned=NULL;
  if(!text)return NULL;
  if(bo_utf8(text,strlen(text)))return text;
  *owned=bo_clean_copy(text);
  return *owned?*owned:"undecodable error detail";
}
static void bo_error_domain(BrObservation *row,const char *stage,const char *domain,int code,const char *text) {
  if(!code)return;
  if(!row->errors)row->errors=sqlite3_str_new(NULL);
  if(!row->errors){row->errors_broken=1;return;}
  char *owned=NULL;const char *shown=bo_detail_text(text?text:strerror(code),&owned);
  if(row->error_count++)sqlite3_str_appendall(row->errors,",");
  sqlite3_str_appendall(row->errors,"{\"stage\":");bo_string(row->errors,stage);
  sqlite3_str_appendall(row->errors,",\"domain\":");bo_string(row->errors,domain);
  sqlite3_str_appendf(row->errors,",\"code\":%d,\"text\":",code);
  bo_string(row->errors,shown);
  sqlite3_str_appendall(row->errors,",\"source\":\"host\",\"qualification\":\"unavailable\"}");
  free(owned);
  if(sqlite3_str_errcode(row->errors))row->errors_broken=1;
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
static int bo_open(BrObservation *row,const char *name) {
  if(row->directory_fd<0){errno=row->directory_error;return -1;}
  return openat(row->directory_fd,name,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
}
static int bo_fixed(BrObservation *row,const char *name,void *value,size_t size) {
  int fd=bo_open(row,name);if(fd<0)return errno;
  int error=br_read_all(fd,value,size);struct stat st;
  if(!error && fstat(fd,&st))error=errno;
  if(!error && (!S_ISREG(st.st_mode) || st.st_size!=(off_t)size))error=EINVAL;
  close(fd);return error;
}
static int bo_digest(BrObservation *row,const char *name,uint64_t *digest) {
  int fd=bo_open(row,name);if(fd<0)return errno;
  unsigned char bytes[4096];uint64_t value=0xcbf29ce484222325ULL;
  int error=0;
  for(;;) {
    ssize_t n=read(fd,bytes,sizeof(bytes));
    if(n<0 && errno==EINTR)continue;
    if(n<0){error=errno;break;}
    if(!n)break;
    for(ssize_t i=0;i<n;i++){value^=bytes[i];value*=0x100000001b3ULL;}
  }
  close(fd);if(!error)*digest=value;return error;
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
  free(paths[0]);sqlite3_free(paths[1]);free(paths[2]);free(suffix);free(key);
  return result;
}
static int bo_owner_query(const struct stat *held,const char *directory,BrOwnerRecord *record,BrOwnerState *state,int *answered,int *registered) {
  *answered=0;*registered=0;
  int socket=-1;int error=br_observation_connect_stat(held,record,&socket);
  if(error)return error;
  BrInstanceFrame reply={0};
  error=br_instance_exchange(socket,(BrInstanceFrame){.op=BI_ATTACH,.owner=record->token,
    .epoch=record->epoch,.length=strlen(directory)+1},directory,-1,&reply);
  if(!error && (reply.owner!=record->token || reply.epoch!=record->epoch))error=ESTALE;
  if(!error) {
    /* A registered attempt answers BI_HELLO with the full keeper state; only
       a missing job or a request error answers BI_REPLY. The frame attempt
       and generation repeat the payload keeper identity, so both replies are
       checked against the answering incarnation and each other. */
    *answered=1;
    if(reply.op==BI_HELLO) {
      if(reply.length!=sizeof(*state))error=EPROTO;
      else if(!(error=br_read_all(socket,state,sizeof(*state)))) {
        if(state->owner!=record->token || state->epoch!=record->epoch ||
           state->attempt!=reply.attempt || state->generation!=reply.generation ||
           !state->attempt || state->observing>1 || state->status_known>1)error=EPROTO;
        else *registered=1;
      }
    } else if(reply.op==BI_REPLY) {
      if(reply.error==ENOENT) {if(reply.length)error=EPROTO;}
      else if(reply.error)error=reply.error;
      else error=EPROTO;
    } else error=EPROTO;
  }
  close(socket);return error;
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
  if(!error) {
    memcpy(&keep_stdin,flags,4);memcpy(&reserved,flags+4,4);
    (void)keep_stdin;(void)reserved;value=bo_mix(value,flags,sizeof(flags));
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
  if(!error && (fstat(fd,&st) || !S_ISREG(st.st_mode) || (uint64_t)st.st_size!=total))error=EINVAL;
  if(!error) for(int i=0;i<count;i++) {
    size_t n=(size_t)lengths[i];
    if(i==0 || i==4) {if(!n || field[i][n-1] || !field[i][0]){error=EINVAL;break;}}
    else if(i!=3 && i!=7 && strlen(field[i])!=n){error=EINVAL;break;}
  }
  /* An RP2 manifest binds the prepared artifact bytes by SHA-256. The name is
     validated before use and the digest is rehashed from the held directory,
     so a substituted artifact or digest fails shut here. */
  if(!error && count==8) {
    size_t name_length=(size_t)lengths[6];
    if(lengths[7]!=32)error=EINVAL;
    else error=br_artifact_name_ok(field[6],name_length);
    if(!error) {
      int artifact=openat(row->directory_fd,field[6],O_RDONLY|O_CLOEXEC);
      if(artifact<0)error=errno;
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
        close(artifact);
        if(!error && memcmp(held,field[7],sizeof(held)))error=EINVAL;
      }
    }
  }
  for(int i=0;i<count;i++)free(field[i]);
  close(fd);if(!error)*digest=value;return error;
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
  /* The keeper creates the receipt exclusive and read-only; any other mode
     means the bytes carry no keeper provenance even when they parse. */
  struct stat status_info;
  if(!fstat(fd,&status_info))row->status_mode=(unsigned int)status_info.st_mode;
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
  bo_native(row);bo_status(row);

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
  row->owner_error=bo_owner_query(&call->database_stat,row->column[BO_DIRECTORY],&row->owner,&row->job,&row->owner_answered,&row->job_registered);
  bo_error(row,"owner",row->owner_error,NULL);
  row->status_conflict=(!row->status_error && !strcmp(row->native_state,"alive")) ||
    (!row->status_error && row->job_registered && row->job.status_known && row->job.status!=row->status_value);
}
/* Admission binds the actual opened SQLite main file to the independently held
   descriptor, mirroring the source-owned binding order: VFS identity, the
   opened name, a move check, realpath and stat, a second move check, then
   the held-descriptor comparison. URI names are refused outright. */
static int bo_database_admit(BrObservationCall *call) {
  if(!strncmp(call->database,"file:",5)){bo_note(call,"database URI paths are not admitted");return EINVAL;}
  sqlite3_vfs *vfs=sqlite3_vfs_find(NULL);
  const char *filename=sqlite3_db_filename(call->db,"main");
  if(!filename || !*filename || !strcmp(filename,":memory:")){bo_note(call,"database has no opened main file");return EINVAL;}
  char *vfs_name=NULL;
  int code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_VFSNAME,&vfs_name);
  if(code!=SQLITE_OK || !vfs_name || !vfs || strcmp(vfs->zName,vfs_name)) {
    sqlite3_free(vfs_name);bo_note(call,"database VFS is not the default VFS");return EIO;
  }
  sqlite3_free(vfs_name);
  int moved=-1;
  code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_HAS_MOVED,&moved);
  if(code!=SQLITE_OK || moved!=0){bo_note(call,"database move detection unavailable or the file moved during open");return ESTALE;}
  char *resolved=realpath(filename,NULL);
  if(!resolved){int error=errno;bo_note(call,strerror(error));return error;}
  struct stat info;
  if(stat(resolved,&info)){int error=errno;bo_note(call,strerror(error));free(resolved);return error;}
  if(!S_ISREG(info.st_mode)){bo_note(call,"opened database file is not a regular file");free(resolved);return EINVAL;}
  if(!info.st_dev || !info.st_ino){bo_note(call,"opened database file has no device identity");free(resolved);return EINVAL;}
  moved=-1;
  code=sqlite3_file_control(call->db,"main",SQLITE_FCNTL_HAS_MOVED,&moved);
  if(code!=SQLITE_OK || moved!=0){bo_note(call,"database file moved during admission");free(resolved);return ESTALE;}
  if(!bo_same_stat(info,call->database_stat)){bo_note(call,"opened database file differs from the held descriptor");free(resolved);return ESTALE;}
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
  BrOwnerRecord owner={0};BrOwnerState job={0};int answered=0,registered=0;
  int error=bo_owner_query(&call->database_stat,row->column[BO_DIRECTORY],&owner,&job,&answered,&registered);
  row->owner_final=error==row->owner_error && answered==row->owner_answered && registered==row->job_registered;
  if(answered)row->owner_final=row->owner_final && owner.token==row->owner.token && owner.epoch==row->owner.epoch;
  if(registered)row->owner_final=row->owner_final && job.attempt==row->job.attempt && job.generation==row->job.generation;
  if(!row->owner_final)bo_error(row,"owner-final",ESTALE,"owner or job incarnation changed during observation");
  if(final_error)bo_error_sqlite(row,"final-row",final_error,final_text);
  else if(!row->final_row)bo_error(row,"final-row",ESTALE,"session or execution changed during observation");
  if(!call->database_match)bo_error(row,"database-final",ESTALE,"physical database binding changed during observation");
}
static void bo_birth_json(sqlite3_str *out,BrBirth birth,int error) {
  if(error){sqlite3_str_appendall(out,"null");return;}
  sqlite3_str_appendf(out,"{\"pid\":\"%d\",\"first\":",birth.pid);bo_u64(out,birth.first);
  sqlite3_str_appendall(out,",\"second\":");bo_u64(out,birth.second);sqlite3_str_appendall(out,"}");
}
static char *bo_envelope(BrObservationCall *call,BrObservation *row) {
  if(row->errors_broken || (row->errors && sqlite3_str_errcode(row->errors)))return NULL;
  sqlite3_str *out=sqlite3_str_new(NULL);
  /* Full identity acceptance additionally requires the manifest schema and the
     lifecycle authority: without them the generation claim stays unqualified.
     An absent bootstrap file is ordinary and stays neutral. Any final-stage
     failure clears every acceptance flag even when a partial final snapshot
     compared equal. */
  int bound=!call->final_error && call->database_match && row->final_row && row->files_final && row->admission_match && !row->admission_error &&
    !row->manifest_error && !row->lifecycle_error;
  int owner_bound=bound && row->owner_final && !row->owner_error && row->job_registered;
  /* A status file the keeper wrote is exclusive-created read-only. Parsed
     bytes in any other mode stay raw facts: they can be a substituted file
     beside a validated ended generation, never a known receipt. */
  int mode_ok=(row->status_mode&0777)==0400;
  int ended=!strcmp(row->native_state,"ended");
  int file_known=bound && mode_ok && !row->birth_error && !row->status_error && ended && !row->status_conflict;
  int owner_known=owner_bound && !row->birth_error && row->job.status_known && br_wait_value((unsigned)row->job.status) &&
    ended && !row->status_conflict;
  int known=file_known || owner_known;int value=file_known?row->status_value:row->job.status;
  sqlite3_str_appendall(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":");
  sqlite3_str_appendall(out,row->column[BO_RECORDED]);
  sqlite3_str_appendall(out,",\"binding\":{\"database\":{\"comparison\":");bo_string(out,call->database_match?"matched":"mismatched");
  sqlite3_str_appendall(out,",\"device\":");bo_u64(out,(uint64_t)call->database_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");bo_u64(out,(uint64_t)call->database_stat.st_ino);
  sqlite3_str_appendall(out,"},\"directory\":{\"comparison\":");bo_string(out,row->directory_error?"unavailable":row->files_final?"matched":"mismatched");
  sqlite3_str_appendall(out,",\"device\":");if(row->directory_error)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->directory_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");if(row->directory_error)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->directory_stat.st_ino);
  sqlite3_str_appendall(out,"},\"admission\":{\"comparison\":");bo_string(out,row->admission_error?"unavailable":row->admission_match?"matched":"mismatched");
  sqlite3_str_appendall(out,",\"schema\":");if(row->admission_error)sqlite3_str_appendall(out,"null");else sqlite3_str_appendf(out,"%u",row->admission.schema);
  sqlite3_str_appendall(out,",\"checksum\":");if(row->admission_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->admission.check);
  const char *guard_cmp="unavailable";
  if(!row->admission_error && row->admission.guard_inode && !row->guard_error && row->guard_found)
    guard_cmp=row->guard_match?"matched":"mismatched";
  sqlite3_str_appendall(out,",\"sessionGuard\":{\"comparison\":");bo_string(out,guard_cmp);
  sqlite3_str_appendall(out,",\"device\":");if(!row->guard_found)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->guard_stat.st_dev);
  sqlite3_str_appendall(out,",\"inode\":");if(!row->guard_found)sqlite3_str_appendall(out,"null");else bo_u64(out,(uint64_t)row->guard_stat.st_ino);
  sqlite3_str_appendall(out,",\"recordedInode\":");if(row->admission_error || !row->admission.guard_inode)sqlite3_str_appendall(out,"null");else bo_u64(out,row->admission.guard_inode);
  sqlite3_str_appendall(out,"}");
  /* Cross-domain links the retained schema cannot prove stay explicit. The
     manifest holds the admitted argv but no recorded argv witness exists;
     the lifecycle expected digest keeps no preimage; no witness binds the
     saved birth, the keeper state, or the status bytes to the session. */
  sqlite3_str_appendall(out,",\"links\":{\"manifestArgvToNative\":\"unavailable\",\"lifecycleExpectedToAdmission\":\"unavailable\",\"birthToSession\":\"unavailable\",\"keeperToBirth\":\"unavailable\",\"statusFileToNative\":\"unavailable\"}");
  sqlite3_str_appendall(out,"},\"manifestDigest\":");if(row->manifest_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->manifest_digest);
  sqlite3_str_appendall(out,",\"bootstrapDigest\":");if(row->bootstrap_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->bootstrap_digest);
  sqlite3_str_appendall(out,",\"digestEncoding\":\"fnv1a64-decimal\",\"finalRow\":");bo_string(out,row->final_row?"matched":"mismatched");
  sqlite3_str_appendall(out,",\"retainedFiles\":");bo_string(out,row->directory_error?"unavailable":row->files_final?"matched":"mismatched");
  sqlite3_str_appendall(out,",\"ownerIncarnation\":");bo_string(out,row->owner_answered?(row->owner_final?"matched":"mismatched"):"unavailable");
  sqlite3_str_appendall(out,"},\"nativeGeneration\":{\"state\":");bo_string(out,bound?row->native_state:"unknown");
  sqlite3_str_appendall(out,",\"sampledState\":");bo_string(out,row->native_state);
  sqlite3_str_appendall(out,",\"savedBirth\":");bo_birth_json(out,row->saved,row->birth_error);
  sqlite3_str_appendall(out,",\"sampledBirth\":");bo_birth_json(out,row->current,row->birth_error?row->birth_error:row->current_error);
  sqlite3_str_appendall(out,",\"comparison\":");bo_string(out,row->birth_match==1?"matched":row->birth_match==-1?"mismatched":"unavailable");
  sqlite3_str_appendall(out,",\"lifetimeRegistration\":");bo_string(out,row->registration);
  sqlite3_str_appendall(out,",\"readiness\":");bo_string(out,row->readiness);
  sqlite3_str_appendall(out,",\"source\":\"retained-birth-and-kernel-lifetime\"},\"custody\":{\"ownerQuery\":");
  bo_string(out,row->owner_answered?(row->owner_error?"failed":"answered"):row->owner_error==EINVAL?"malformed":row->owner_error==ENOENT || row->owner_error==ECONNREFUSED?"absent":"failed");
  sqlite3_str_appendall(out,",\"job\":");bo_string(out,row->owner_answered && !row->owner_error?(row->job_registered?"registered":"missing"):"unknown");
  sqlite3_str_appendall(out,",\"ownerToken\":");if(row->owner_answered)bo_u64(out,row->owner.token);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"ownerEpoch\":");if(row->owner_answered)bo_u64(out,row->owner.epoch);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"jobAttempt\":");if(row->job_registered)bo_u64(out,row->job.attempt);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"jobGeneration\":");if(row->job_registered)bo_u64(out,row->job.generation);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"keeperLiveness\":");bo_string(out,owner_bound?"answered":"unknown");
  sqlite3_str_appendall(out,",\"controlFile\":");bo_string(out,row->control_present?"present":row->control_error==ENOENT?"absent":"unavailable");
  sqlite3_str_appendall(out,",\"observer\":");bo_string(out,owner_bound?(row->job.observing?"present":"absent"):"unknown");
  int version=owner_bound && (row->job.reserved&0x80000000u);
  /* The owner declares its terminal receipt unobtainable (for example its
     retained recorder never persisted one). That explicit signal is a fact,
     not an observation failure, so it rides beside the file outcome rather
     than replacing it. */
  int unavailable=owner_bound && (row->job.reserved&8u);
  sqlite3_str_appendall(out,",\"observerReadiness\":");bo_string(out,version?(row->job.reserved&4u?"ready":"not-ready"):"unknown");
  /* Release is the witnessed owner-release fact. Drain needs actual stream
     evidence: an alive generation necessarily holds its streams open, while
     completion needs the release fact beside a reaped generation. An ended
     generation without release, or any unbound observation, leaves drain
     unknown; another process can still inherit a stream the leader drops. */
  int alive=!strcmp(row->native_state,"alive");
  int released=version && (row->job.reserved&2u);
  sqlite3_str_appendall(out,",\"release\":");bo_string(out,version?(released?"complete":"pending"):"unknown");
  sqlite3_str_appendall(out,",\"releaseSource\":");bo_string(out,version?"owner-release-protocol":NULL);
  sqlite3_str_appendall(out,",\"drain\":");bo_string(out,alive&&bound?"pending":ended&&released?"complete":"unknown");
  sqlite3_str_appendall(out,",\"drainSource\":");bo_string(out,alive&&bound?"native-generation":ended&&released?"owner-release-protocol":NULL);
  sqlite3_str_appendall(out,",\"ownerStatusUnavailable\":");if(!owner_bound)sqlite3_str_appendall(out,"null");else sqlite3_str_appendall(out,unavailable?"true":"false");
  sqlite3_str_appendall(out,",\"spoolBytes\":");if(row->spool_error)sqlite3_str_appendall(out,"null");else bo_u64(out,row->spool_bytes);
  sqlite3_str_appendall(out,",\"ownerSpoolBytes\":");if(row->job_registered)bo_u64(out,row->job.spool_bytes);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"checkpointOffset\":null,\"checkpointQualification\":\"unavailable\"},\"retainedStatus\":{\"known\":");
  sqlite3_str_appendall(out,known?"true":"false");
  sqlite3_str_appendall(out,",\"outcome\":");bo_string(out,row->status_conflict?"conflicting":known?"known":!row->status_error&&ended&&bound?"unqualified":row->status_error==EINVAL?"malformed":row->status_error==ENOENT?"absent":row->status_error?"unreadable":"unqualified");
  sqlite3_str_appendall(out,",\"source\":");bo_string(out,known?(file_known?(owner_known?"file-and-owner":"file"):"owner"):NULL);
  sqlite3_str_appendall(out,",\"rawWait\":");if(known)sqlite3_str_appendf(out,"%d",value);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"exitCode\":");if(known && WIFEXITED(value))sqlite3_str_appendf(out,"%d",WEXITSTATUS(value));else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"signal\":");if(known && WIFSIGNALED(value))sqlite3_str_appendf(out,"%d",WTERMSIG(value));else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"coreDumped\":");if(known && WIFSIGNALED(value))sqlite3_str_appendall(out,(value&128)?"true":"false");else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"fileBytesHex\":");bo_string(out,row->status_hex);
  sqlite3_str_appendall(out,",\"fileRawWait\":");if(!row->status_error)sqlite3_str_appendf(out,"%d",row->status_value);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"ownerRawWait\":");if(row->job_registered && row->job.status_known)sqlite3_str_appendf(out,"%d",row->job.status);else sqlite3_str_appendall(out,"null");
  sqlite3_str_appendall(out,",\"generationBinding\":");bo_string(out,bound?"matched":"unavailable");
  sqlite3_str_appendall(out,"},\"errors\":[");sqlite3_str_appendall(out,sqlite3_str_value(row->errors)?sqlite3_str_value(row->errors):"");
  sqlite3_str_appendall(out,"]}");
  /* An allocation failure anywhere above refuses the envelope rather than
     emitting nulls that would read as unavailable evidence. */
  if(!out || sqlite3_str_errcode(out)!=SQLITE_OK){sqlite3_free(sqlite3_str_finish(out));return NULL;}
  return sqlite3_str_finish(out);
}
/* A tuple the projection sees but the snapshot never captured arrived after
   the snapshot and has no probed observation. It is represented separately
   with a null record and an explicit snapshot error, never with a guess. */
static char *bo_fresh_envelope(void) {
  sqlite3_str *out=sqlite3_str_new(NULL);
  sqlite3_str_appendf(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":null,\"binding\":null,\"nativeGeneration\":null,\"custody\":null,\"retainedStatus\":null,\"errors\":[{\"stage\":\"snapshot\",\"domain\":\"errno\",\"code\":%d,\"text\":\"tuple arrived after the snapshot; no probed observation\",\"source\":\"database\",\"qualification\":\"unavailable\"}]}",ESTALE);
  if(!out || sqlite3_str_errcode(out)!=SQLITE_OK){sqlite3_free(sqlite3_str_finish(out));return NULL;}
  return sqlite3_str_finish(out);
}
/* A captured row the projection no longer returns keeps its recorded
   execution beside an unavailable binding; the row error list already names
   the final-row, binding-final or database-final cause. */
static char *bo_captured_envelope(BrObservationCall *call,BrObservation *row) {
  (void)call;
  if(row->errors && sqlite3_str_errcode(row->errors))return NULL;
  const char *recorded=row->column[BO_RECORDED];
  if(!recorded || !*recorded)return NULL;
  sqlite3_str *out=sqlite3_str_new(NULL);
  sqlite3_str_appendall(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":");
  sqlite3_str_append(out,recorded,strlen(recorded));
  sqlite3_str_appendall(out,",\"binding\":null,\"nativeGeneration\":null,\"custody\":null,\"retainedStatus\":null,\"errors\":[");
  sqlite3_str_appendall(out,sqlite3_str_value(row->errors)?sqlite3_str_value(row->errors):"");
  sqlite3_str_appendall(out,"]}");
  if(!out || sqlite3_str_errcode(out)!=SQLITE_OK){sqlite3_free(sqlite3_str_finish(out));return NULL;}
  return sqlite3_str_finish(out);
}
static void bo_function(sqlite3_context *context,int count,sqlite3_value **values) {
  BrObservationCall *call=sqlite3_user_data(context);
  call->database_match=call->database_match && bo_database_current(call);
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
  char *json=found?(found->projected=1,bo_envelope(call,found)):bo_fresh_envelope();
  if(!json)sqlite3_result_error_nomem(context);
  else sqlite3_result_text(context,json,-1,sqlite3_free);
}
static int bo_prepare(sqlite3 *db,const char *sql,sqlite3_stmt **stmt) {
  const char *tail=NULL;int code=sqlite3_prepare_v2(db,sql,-1,stmt,&tail);
  if(code!=SQLITE_OK)return code;
  while(tail && (*tail==' ' || *tail=='\n' || *tail=='\r' || *tail=='\t'))tail++;
  if(!*stmt || !sqlite3_stmt_readonly(*stmt) || (tail && *tail)) {
    sqlite3_finalize(*stmt);*stmt=NULL;return SQLITE_MISUSE;
  }
  return SQLITE_OK;
}
static int bo_snapshot(BrObservationCall *call,int final) {
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,call->selection,&stmt);
  if(code!=SQLITE_OK)return code;
  if(sqlite3_column_count(stmt)!=BO_COLUMNS){sqlite3_finalize(stmt);bo_note(call,"selection did not return sixteen observation columns");return SQLITE_MISMATCH;}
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
        if(value && memchr(value,0,(size_t)size)){code=SQLITE_MISMATCH;bo_note(call,"recorded text contains NUL");break;}
        if(value && !bo_utf8(value,(size_t)size)){code=SQLITE_MISMATCH;bo_note(call,"recorded text is not valid UTF-8");break;}
        row->column[i]=strdup(value?value:"");
        if(!row->column[i]){code=SQLITE_NOMEM;break;}
      }
      if(code!=SQLITE_ROW)break;
      for(BrObservation *old=row->next;old;old=old->next)
        if(!strcmp(old->column[BO_SESSION],row->column[BO_SESSION]) &&
           !strcmp(old->column[BO_ATTEMPT],row->column[BO_ATTEMPT])){code=SQLITE_CONSTRAINT;bo_note(call,"duplicate session/attempt tuple in selection snapshot");}
      if(code!=SQLITE_ROW)break;
    }
  }
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);return code==SQLITE_OK?ended:code;
}
static int bo_output(BrObservationCall *call) {
  sqlite3_stmt *stmt=NULL;int code=bo_prepare(call->db,call->projection,&stmt);
  if(code!=SQLITE_OK)return code;
  sqlite3_str *output=sqlite3_str_new(NULL);
  int rows=0;
  while((code=sqlite3_step(stmt))==SQLITE_ROW) {
    int line=0;int columns=sqlite3_column_count(stmt);
    for(int i=0;i<columns;i++) {
      const char *value=(const char *)sqlite3_column_text(stmt,i);int length=sqlite3_column_bytes(stmt,i);
      /* The observation function is total, so a null column is a failure,
         not a skippable absence. */
      if(!value){code=SQLITE_MISMATCH;break;}
      if(memchr(value,0,(size_t)length)){code=SQLITE_MISMATCH;break;}
      if(!bo_utf8(value,(size_t)length)){code=SQLITE_MISMATCH;break;}
      sqlite3_str_append(output,value,length);
      sqlite3_str_appendall(output,i+1==columns?"\n":"\t");
      line=1;
    }
    if(code!=SQLITE_ROW)break;
    rows+=line;
  }
  if(code==SQLITE_DONE)code=SQLITE_OK;
  int ended=sqlite3_finalize(stmt);if(code==SQLITE_OK)code=ended;
  /* Captured rows the projection no longer returns keep their recorded
     execution beside an unavailable binding. */
  if(code==SQLITE_OK) for(BrObservation *row=call->rows;row && code==SQLITE_OK;row=row->next) {
    if(row->projected)continue;
    char *captured=bo_captured_envelope(call,row);
    if(!captured){code=SQLITE_NOMEM;break;}
    sqlite3_str_append(output,captured,strlen(captured));
    sqlite3_str_appendall(output,"\n");
    free(captured);rows++;
  }
  int broken=!output || sqlite3_str_errcode(output)!=SQLITE_OK;
  char *text=output?sqlite3_str_finish(output):NULL;
  if(broken){sqlite3_free(text);bo_note(call,"out of memory projecting observations");return SQLITE_NOMEM;}
  if(code!=SQLITE_OK){sqlite3_free(text);return code;}
  if(!rows) {
    sqlite3_free(text);
    text=sqlite3_mprintf("{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":null,\"binding\":null,\"nativeGeneration\":null,\"custody\":null,\"retainedStatus\":null,\"errors\":[{\"stage\":\"snapshot\",\"domain\":\"errno\",\"code\":%d,\"text\":\"No recorded execution for this session.\",\"source\":\"database\",\"qualification\":\"unavailable\"}]}\n",ENOENT);
    if(!text)return SQLITE_NOMEM;
  }
  sqlite3_free(call->output);call->output=text;
  call->length=text?strlen(text):0;
  return text?SQLITE_OK:SQLITE_NOMEM;
}
/* The projection failed after a valid snapshot: emit every captured row
   with its recorded execution and unavailable binding instead of losing it. */
static int bo_output_captured(BrObservationCall *call,int code) {
  const char *text=call->db?sqlite3_errmsg(call->db):strerror(code);
  sqlite3_str *output=sqlite3_str_new(NULL);
  for(BrObservation *row=call->rows;row;row=row->next) {
    bo_error_sqlite(row,"projection",code,text);
    char *captured=bo_captured_envelope(call,row);
    if(!captured){sqlite3_free(sqlite3_str_finish(output));return SQLITE_NOMEM;}
    sqlite3_str_append(output,captured,strlen(captured));
    sqlite3_str_appendall(output,"\n");
    free(captured);
  }
  int broken=!output || sqlite3_str_errcode(output)!=SQLITE_OK;
  char *joined=output?sqlite3_str_finish(output):NULL;
  if(broken){sqlite3_free(joined);return SQLITE_NOMEM;}
  sqlite3_free(call->output);call->output=joined;
  call->length=joined?strlen(joined):0;
  return joined?SQLITE_OK:SQLITE_NOMEM;
}
static void bo_call(IoWork *work) {
  BrObservationCall *call=(BrObservationCall *)work->data;
  call->database_fd=open(call->database,O_RDONLY|O_CLOEXEC);
  if(call->database_fd<0){call->error=errno;call->error_is_sqlite=0;bo_note(call,strerror(errno));return;}
  if(fstat(call->database_fd,&call->database_stat)){call->error=errno;call->error_is_sqlite=0;bo_note(call,strerror(errno));return;}
  if(!S_ISREG(call->database_stat.st_mode)){call->error=EINVAL;call->error_is_sqlite=0;bo_note(call,"database path is not a regular file");return;}
  int code=sqlite3_open_v2(call->database,&call->db,SQLITE_OPEN_READONLY,NULL);
  if(code!=SQLITE_OK){call->error=code;call->error_is_sqlite=1;bo_note(call,call->db?sqlite3_errmsg(call->db):"cannot open database read-only");return;}
  code=bo_database_admit(call);
  call->database_match=code==SQLITE_OK;
  if(code!=SQLITE_OK){call->error=code;call->error_is_sqlite=0;return;}
  code=sqlite3_create_function_v2(call->db,"baton_observation",2,SQLITE_UTF8,call,bo_function,NULL,NULL,NULL);
  if(code==SQLITE_OK)code=sqlite3_exec(call->db,"BEGIN",NULL,NULL,NULL);
  if(code==SQLITE_OK)code=bo_snapshot(call,0);
  int commit=sqlite3_exec(call->db,"ROLLBACK",NULL,NULL,NULL);if(code==SQLITE_OK)code=commit;
  if(code!=SQLITE_OK){call->error=code;call->error_is_sqlite=1;bo_note(call,call->detail?call->detail:call->db?sqlite3_errmsg(call->db):strerror(code));return;}
  for(BrObservation *row=call->rows;row;row=row->next)bo_probe(call,row);
  code=sqlite3_exec(call->db,"BEGIN",NULL,NULL,NULL);
  int final_error=SQLITE_OK;const char *final_text=NULL;
  if(code==SQLITE_OK)code=bo_snapshot(call,1);
  /* A failed final snapshot keeps the recorded rows: every envelope reports
     the final-stage failure beside its snapshot instead of losing it, and no
     acceptance flag survives it. The message handle stays valid through
     finalization below. */
  if(code!=SQLITE_OK){final_error=code;final_text=call->detail?call->detail:call->db?sqlite3_errmsg(call->db):strerror(code);bo_note(call,final_text);}
  call->final_error=final_error;
  call->database_match=bo_database_current(call);
  for(BrObservation *row=call->rows;row;row=row->next)bo_finalize(call,row,final_error,final_text);
  code=bo_output(call);
  sqlite3_exec(call->db,"ROLLBACK",NULL,NULL,NULL);
  if(code!=SQLITE_OK && call->rows)code=bo_output_captured(call,code);
  if(code!=SQLITE_OK){call->error=code;call->error_is_sqlite=1;bo_note(call,call->db?sqlite3_errmsg(call->db):strerror(code));}
}
static void bo_free(BrObservationCall *call) {
  while(call->rows) {
    BrObservation *row=call->rows;call->rows=row->next;
    for(int i=0;i<BO_COLUMNS;i++)free(row->column[i]);
    if(row->directory_fd>=0)close(row->directory_fd);
    if(row->errors)sqlite3_free(sqlite3_str_finish(row->errors));
    sqlite3_free(row->status_hex);free(row);
  }
  if(call->db)sqlite3_close(call->db);
  if(call->database_fd>=0)close(call->database_fd);
  free(call->database);free(call->selection);free(call->projection);
  sqlite3_free(call->output);free(call->detail);free(call);
}
#ifdef CID_INSTANCE_OBSERVE
static Term baton_instance_observe_pack(Env env,IoWork *work) {
  BrObservationCall *call=(BrObservationCall *)work->data;
  Term result;
  if(call->error) {
    /* A snapshot failure has no recorded row. Its envelope retains the code
       with its explicit errno/SQLite domain. */
    sqlite3_str *out=sqlite3_str_new(NULL);
    sqlite3_str_appendall(out,"{\"schema\":\"baton.attempt-observation.v1\",\"recordedExecution\":null,\"binding\":null,\"nativeGeneration\":null,\"custody\":null,\"retainedStatus\":null,\"errors\":[{\"stage\":\"snapshot\",\"domain\":");
    bo_string(out,call->error_is_sqlite?"sqlite":"errno");
    sqlite3_str_appendf(out,",\"code\":%d,\"text\":",call->error);
    /* The recorded detail names the exact filesystem cause; the database
       message handle alone would report a stale SQLite error for it. */
    char *owned=NULL;
    const char *raw=call->detail?call->detail:(call->db?sqlite3_errmsg(call->db):strerror(call->error));
    bo_string(out,bo_detail_text(raw,&owned));
    free(owned);
    sqlite3_str_appendall(out,",\"source\":\"database\",\"qualification\":\"unavailable\"}]}");
    char *body=(!out || sqlite3_str_errcode(out)!=SQLITE_OK)?NULL:sqlite3_str_finish(out);
    if(!out)result=io_fail(env,ENOMEM,NULL);
    else if(body){result=io_done(env,io_str(env,body,strlen(body)));sqlite3_free(body);}
    else result=io_fail(env,ENOMEM,NULL);
  } else result=io_done(env,io_str(env,call->output?call->output:"",call->length));
  bo_free(call);return result;
}
static Term baton_instance_observe_run(Env env,Term *fields,IoWork *work) {
  BrObservationCall *call=calloc(1,sizeof(*call));if(!call)return io_fail(env,ENOMEM,NULL);
  call->database_fd=-1;
  u64 sizes[3]={0};
  call->database=io_cstr(env,fields[0],&sizes[0]);
  call->selection=io_cstr(env,fields[1],&sizes[1]);
  call->projection=io_cstr(env,fields[2],&sizes[2]);
  if(!call->database || !call->selection || !call->projection) {bo_free(call);return io_fail(env,ENOMEM,NULL);}
  if(strlen(call->database)!=sizes[0] || strlen(call->selection)!=sizes[1] || strlen(call->projection)!=sizes[2]) {bo_free(call);return io_fail(env,EINVAL,"observation argument contains NUL");}
  work->data=(char *)call;return io_work(work,bo_call,baton_instance_observe_pack);
}
static void __attribute__((constructor)) baton_instance_observe_use(void) {
  io_eff(CID_INSTANCE_OBSERVE,baton_instance_observe_run,0);
}
#endif
