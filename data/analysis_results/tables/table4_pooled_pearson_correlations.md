| feature_pair                |   hardware_rpi |   docker |   proxmox_lxc |   combined |
|:----------------------------|---------------:|---------:|--------------:|-----------:|
| RMSE <-> Var(u)             |           0.69 |     0.42 |         -0.12 |       0.71 |
| Var(u) <-> u_delta_rms      |           0.49 |     0.9  |          0.92 |       0.55 |
| RMSE <-> u_delta_rms        |           0.45 |    -0.01 |         -0.3  |       0.54 |
| delay_ms <-> RMSE           |           0.26 |    -0.71 |         -0.37 |       0.16 |
| jitter_ms <-> Var(u)        |          -0.21 |    -0.2  |          0.34 |      -0.14 |
| delay_ms <-> adversary_rate |          -0.47 |    -0.49 |         -0.49 |      -0.48 |