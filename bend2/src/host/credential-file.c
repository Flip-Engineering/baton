#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#if defined(CID_CREDENTIALFILE_ACQUIRE) || defined(CID_CREDENTIALFILE_RELEASE) || defined(CID_CREDENTIALFILE_PREPARE) || defined(CID_CREDENTIALFILE_PUBLISH)

/* Claude Code's proper-lockfile directory paths and stale times. */
static const char *const credential_suffix[] = {
  "/.oauth_refresh.lock", ".lock", "/.storage-write.lock"
};
static const int credential_stale[] = {60, 60, 15};
enum { CREDENTIAL_LOCKS = sizeof(credential_stale) / sizeof(credential_stale[0]) };

enum CredentialOperation { CRED_ACQUIRE, CRED_RELEASE, CRED_PREPARE, CRED_PUBLISH };

typedef struct {
  char *path, *directory, *value;
  size_t length;
  int fd[CREDENTIAL_LOCKS], error;
  const char *detail;
  enum CredentialOperation operation;
} BatonCredentialFile;

static char *credential_path(const char *base, const char *suffix) {
  size_t length = strlen(base) + strlen(suffix) + 1;
  char *path = malloc(length);
  if (path) snprintf(path, length, "%s%s", base, suffix);
  return path;
}

static struct timespec credential_mtime(const struct stat *info) {
#ifdef __APPLE__
  return info->st_mtimespec;
#else
  return info->st_mtim;
#endif
}

static int credential_fresh(const struct stat *info, int stale, int *fresh) {
  struct timespec now;
  if (clock_gettime(CLOCK_REALTIME, &now)) return errno;
  struct timespec modified = credential_mtime(info);
  time_t seconds = now.tv_sec - modified.tv_sec;
  *fresh = seconds < stale || (seconds == stale && now.tv_nsec < modified.tv_nsec);
  return 0;
}

static int credential_same_inode(const struct stat *first, const struct stat *second) {
  return first->st_dev == second->st_dev && first->st_ino == second->st_ino;
}

static int credential_owned(const char *path, int fd, int stale) {
  struct stat held, named;
  if (fstat(fd, &held) || lstat(path, &named)) return errno;
  if (!credential_same_inode(&held, &named)) return ESTALE;
  int fresh;
  int error = credential_fresh(&named, stale, &fresh);
  return error ? error : fresh ? 0 : ESTALE;
}

static int credential_acquire(const char *path, int stale, int *fd) {
  if (mkdir(path, 0700)) {
    if (errno != EEXIST) return errno;
    struct stat found, current;
    if (lstat(path, &found)) return errno;
    if (!S_ISDIR(found.st_mode)) return ENOTDIR;
    int fresh;
    int error = credential_fresh(&found, stale, &fresh);
    if (error || fresh) return error ? error : EBUSY;
    if (lstat(path, &current)) return errno;
    if (!credential_same_inode(&found, &current)) return EBUSY;
    error = credential_fresh(&current, stale, &fresh);
    if (error || fresh) return error ? error : EBUSY;
    if (rmdir(path) || mkdir(path, 0700)) return errno;
  }
  *fd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
  return *fd < 0 ? errno : 0;
}

static int credential_release(const char *path, int fd, int stale) {
  int error = credential_owned(path, fd, stale);
  if (!error && rmdir(path)) error = errno;
  close(fd);
  return error;
}

static int credential_check(char *const paths[], const int fd[]) {
  for (int i = 0; i < CREDENTIAL_LOCKS; i++) {
    int error = credential_owned(paths[i], fd[i], credential_stale[i]);
    if (error) return error;
  }
  return 0;
}

static int credential_renew(char *const paths[], const int fd[]) {
  for (int i = 0; i < CREDENTIAL_LOCKS; i++) {
    int error = credential_owned(paths[i], fd[i], credential_stale[i]);
    if (error) return error;
    if (futimens(fd[i], NULL)) return errno;
  }
  return credential_check(paths, fd);
}

static int credential_destination(const char *path, struct stat *info) {
  if (lstat(path, info)) return errno;
  return S_ISREG(info->st_mode) ? 0 : EINVAL;
}

static int credential_clear_stage(const char *stage) {
  struct stat info;
  if (lstat(stage, &info)) return errno == ENOENT ? 0 : errno;
  if (!S_ISREG(info.st_mode) || info.st_uid != geteuid() || (info.st_mode & 077))
    return EEXIST;
  return unlink(stage) ? errno : 0;
}

static int credential_write(int fd, const char *value, size_t length) {
  while (length) {
    ssize_t size = write(fd, value, length);
    if (size < 0 && errno == EINTR) continue;
    if (size <= 0) return size ? errno : EIO;
    value += size;
    length -= (size_t)size;
  }
  return fsync(fd) ? errno : 0;
}

static int credential_publish(BatonCredentialFile *call, char *const paths[], const char *stage) {
  struct stat before, after;
  int error = credential_destination(call->path, &before);
  if (error) return error;
  int fd = -1, anonymous = 0;
#if defined(O_TMPFILE) && defined(__linux__)
  if (!access("/proc/self/fd", X_OK)) {
    fd = open(call->directory, O_TMPFILE | O_WRONLY | O_CLOEXEC, 0600);
    anonymous = fd >= 0;
  }
#endif
  if (!anonymous) fd = open(stage, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
  if (fd < 0) return errno;
  if (fchmod(fd, 0600)) error = errno;
  if (!error) error = credential_write(fd, call->value, call->length);
  if (!error) error = credential_destination(call->path, &after);
  if (!error && !credential_same_inode(&before, &after)) error = ESTALE;
  if (!error) error = credential_check(paths, call->fd);
#if defined(O_TMPFILE) && defined(__linux__)
  if (!error && anonymous) {
    char source[64];
    snprintf(source, sizeof(source), "/proc/self/fd/%d", fd);
    if (linkat(AT_FDCWD, source, AT_FDCWD, stage, AT_SYMLINK_FOLLOW)) error = errno;
  }
#endif
  if (!error && rename(stage, call->path)) error = errno;
  if (error) {
    struct stat named, opened;
    if (!fstat(fd, &opened) && !lstat(stage, &named) && credential_same_inode(&opened, &named))
      unlink(stage);
  }
  close(fd);
  return error;
}

static void credential_file_work(IoWork *work) {
  BatonCredentialFile *call = (BatonCredentialFile *)work->data;
  char *paths[CREDENTIAL_LOCKS] = {0};
  for (int i = 0; i < CREDENTIAL_LOCKS; i++) {
    paths[i] = credential_path(call->directory, credential_suffix[i]);
    if (!paths[i]) call->error = ENOMEM;
  }
  if (call->operation == CRED_RELEASE) {
    for (int i = CREDENTIAL_LOCKS - 1; i >= 0; i--) {
      int error = paths[i] ? credential_release(paths[i], call->fd[i], credential_stale[i])
                           : (close(call->fd[i]), ENOMEM);
      if (error && !call->error) call->error = error;
    }
  } else if (!call->error && call->operation == CRED_ACQUIRE) {
    int acquired = 0;
    for (; acquired < CREDENTIAL_LOCKS; acquired++) {
      call->error = credential_acquire(paths[acquired], credential_stale[acquired], &call->fd[acquired]);
      if (call->error) {
        call->detail = credential_suffix[acquired];
        break;
      }
    }
    if (call->error)
      for (int i = acquired - 1; i >= 0; i--)
        credential_release(paths[i], call->fd[i], credential_stale[i]);
  } else if (!call->error) {
    call->error = credential_check(paths, call->fd);
    struct stat info;
    if (!call->error) call->error = credential_destination(call->path, &info);
    if (!call->error) {
      char *stage = credential_path(call->path, ".baton-renewal");
      if (!stage) call->error = ENOMEM;
      else if (call->operation == CRED_PREPARE) {
        call->error = credential_clear_stage(stage);
        if (!call->error) call->error = credential_renew(paths, call->fd);
      } else call->error = credential_publish(call, paths, stage);
      free(stage);
    }
  }
  for (int i = 0; i < CREDENTIAL_LOCKS; i++) free(paths[i]);
}

static Term credential_file_pack(Env env, IoWork *work) {
  BatonCredentialFile *call = (BatonCredentialFile *)work->data;
  Term result;
  if (call->error) result = io_fail(env, call->error, call->detail);
  else if (call->operation == CRED_ACQUIRE)
    result = io_done(env, io_tup(env, (Term)call->fd[0], io_tup(env, (Term)call->fd[1], (Term)call->fd[2])));
  else result = io_done(env, term_pak(CID_UNIT, 0));
  free(call->directory);
  free(call->path);
  free(call->value);
  free(call);
  work->data = NULL;
  return result;
}

static char *credential_input(Env env, Term term, int *error) {
  u64 length = 0;
  char *value = io_cstr(env, term, &length);
  if (!value || strlen(value) != length) *error = EINVAL;
  return value;
}

static Term credential_file_run(Env env, Term *fields, IoWork *work, enum CredentialOperation operation) {
  BatonCredentialFile *call = calloc(1, sizeof(*call));
  if (!call) return io_fail(env, ENOMEM, NULL);
  call->operation = operation;
  int next = 0;
  if (operation == CRED_PREPARE || operation == CRED_PUBLISH)
    call->path = credential_input(env, fields[next++], &call->error);
  call->directory = credential_input(env, fields[next++], &call->error);
  if (operation == CRED_PUBLISH) {
    u64 length = 0;
    call->value = io_cstr(env, fields[next++], &length);
    call->length = (size_t)length;
    if (!call->value) call->error = ENOMEM;
  }
  if (operation != CRED_ACQUIRE)
    for (int i = 0; i < CREDENTIAL_LOCKS; i++) call->fd[i] = (int)fields[next++];
  work->data = (char *)call;
  if (call->error) return credential_file_pack(env, work);
  return io_work(work, credential_file_work, credential_file_pack);
}
#endif

#ifdef CID_CREDENTIALFILE_ACQUIRE
static Term credential_acquire_run(Env e, Term *f, IoWork *w) { return credential_file_run(e, f, w, CRED_ACQUIRE); }
static void __attribute__((constructor)) credential_acquire_use(void) { io_eff(CID_CREDENTIALFILE_ACQUIRE, credential_acquire_run, 0); }
#endif
#ifdef CID_CREDENTIALFILE_RELEASE
static Term credential_release_run(Env e, Term *f, IoWork *w) { return credential_file_run(e, f, w, CRED_RELEASE); }
static void __attribute__((constructor)) credential_release_use(void) { io_eff(CID_CREDENTIALFILE_RELEASE, credential_release_run, 0); }
#endif
#ifdef CID_CREDENTIALFILE_PREPARE
static Term credential_prepare_run(Env e, Term *f, IoWork *w) { return credential_file_run(e, f, w, CRED_PREPARE); }
static void __attribute__((constructor)) credential_prepare_use(void) { io_eff(CID_CREDENTIALFILE_PREPARE, credential_prepare_run, 0); }
#endif
#ifdef CID_CREDENTIALFILE_PUBLISH
static Term credential_publish_run(Env e, Term *f, IoWork *w) { return credential_file_run(e, f, w, CRED_PUBLISH); }
static void __attribute__((constructor)) credential_publish_use(void) { io_eff(CID_CREDENTIALFILE_PUBLISH, credential_publish_run, 0); }
#endif
