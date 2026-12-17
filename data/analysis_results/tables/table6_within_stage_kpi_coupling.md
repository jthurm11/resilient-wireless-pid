| stage                 | kpi_pair               |   N |   pearson_r |   p_pearson | sig_r   |   spearman_rho |   p_spearman | sig_rho   |
|:----------------------|:-----------------------|----:|------------:|------------:|:--------|---------------:|-------------:|:----------|
| stage0_quiet_baseline | RMSE <-> Var(u)        |   9 |      0.8412 |      0.0045 | **      |         0.8167 |       0.0072 | **        |
| stage0_quiet_baseline | RMSE <-> u_delta_rms   |   9 |      0.8006 |      0.0095 | **      |         0.7833 |       0.0125 | *         |
| stage0_quiet_baseline | Var(u) <-> u_delta_rms |   9 |      0.7814 |      0.0129 | *       |         0.7    |       0.0358 | *         |
| stage1_deadtime       | RMSE <-> Var(u)        |  88 |      0.7837 |      0      | ***     |         0.7243 |       0      | ***       |
| stage1_deadtime       | RMSE <-> u_delta_rms   |  88 |      0.5251 |      0      | ***     |         0.4365 |       0      | ***       |
| stage1_deadtime       | Var(u) <-> u_delta_rms |  88 |      0.7236 |      0      | ***     |         0.8094 |       0      | ***       |
| stage2_jitter         | RMSE <-> Var(u)        |  54 |      0.7136 |      0      | ***     |         0.6072 |       0      | ***       |
| stage2_jitter         | RMSE <-> u_delta_rms   |  54 |      0.8154 |      0      | ***     |         0.7907 |       0      | ***       |
| stage2_jitter         | Var(u) <-> u_delta_rms |  54 |      0.4035 |      0.0025 | **      |         0.6858 |       0      | ***       |
| stage3_burst_loss     | RMSE <-> Var(u)        |  35 |      0.4771 |      0.0038 | **      |         0.1622 |       0.3519 | ns        |
| stage3_burst_loss     | RMSE <-> u_delta_rms   |  35 |     -0.1367 |      0.4336 | ns      |        -0.0297 |       0.8655 | ns        |
| stage3_burst_loss     | Var(u) <-> u_delta_rms |  35 |      0.362  |      0.0326 | *       |         0.8924 |       0      | ***       |
| stage4_cross_traffic  | RMSE <-> Var(u)        |  20 |      0.7111 |      0.0004 | ***     |         0.8421 |       0      | ***       |
| stage4_cross_traffic  | RMSE <-> u_delta_rms   |  20 |     -0.5236 |      0.0178 | *       |        -0.2842 |       0.2246 | ns        |
| stage4_cross_traffic  | Var(u) <-> u_delta_rms |  20 |     -0.55   |      0.012  | *       |         0      |       1      | ns        |