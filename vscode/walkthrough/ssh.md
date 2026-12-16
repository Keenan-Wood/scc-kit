# SSH to the SCC

Add this to `~/.ssh/config` on this computer (**in WSL** on Windows), replacing `YOUR_BU_LOGIN`:

```
Host scc
    HostName scc1.bu.edu
    User YOUR_BU_LOGIN
    PasswordAuthentication no
    ControlMaster auto
    ControlPath ~/.ssh/cm-%r@%h-%p
    ControlPersist 10h
    ServerAliveInterval 60
    ServerAliveCountMax 3
    ConnectTimeout 20
```

The first command of the day asks for your password and Duo (**SCC: Open Session**); everything after that reuses the connection for up to 10 hours. **Check Setup** (`scc doctor`) checks this block and the rest.
