# Baton2 native runner systemd files

Install `baton2-native-toolchain-acl.service` as
`/etc/systemd/system/baton2-native-toolchain-acl.service`.

Install `baton2-native-toolchain-acl.conf` as
`/etc/systemd/system/baton2-native-homelab.service.d/10-toolchain-acl.conf`,
`/etc/systemd/system/baton2-native-homelab-2.service.d/10-toolchain-acl.conf`,
and `/etc/systemd/system/baton2-native-homelab-3.service.d/10-toolchain-acl.conf`.
The shared drop-in requires the ACL service before each runner starts.

The ACL service grants `batonci2` and `batonci3` traverse access to the
primary runner and toolchain directories. Each runner start reapplies the ACL
entries.

Run `systemctl daemon-reload` after installing these files. Runner services do
not need to restart while the ACL service is installed.

## Linux compile queue permissions

Each runner needs membership in the group that can write the shared queue.
For a new queue root on a filesystem with POSIX ACLs, provision its access
and default ACLs before bootstrapping the queue client.

```sh
install -d -g baton-compile -m 0770 "$queue_root"
setfacl -m g:baton-compile:rwx,d:g:baton-compile:rwx "$queue_root"
```

The default ACL grants the compile group the requested permissions on new
shared queue directories and files when runners have different primary groups.
Existing queue directories with inherited setgid permissions also work with
`RestrictSUIDSGID=yes`.
