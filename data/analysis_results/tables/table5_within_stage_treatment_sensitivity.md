| stage                | treatment           | algorithm   |   N |   pearson_r |   p_pearson | sig_r   |   spearman_rho |   p_spearman | sig_rho   |
|:---------------------|:--------------------|:------------|----:|------------:|------------:|:--------|---------------:|-------------:|:----------|
| stage1_deadtime      | delay_ms            | discrete    |  30 |      0.6338 |      0.0002 | ***     |         0.5982 |       0.0005 | ***       |
| stage1_deadtime      | delay_ms            | smith       |  28 |      0.2927 |      0.1307 | ns      |         0.2548 |       0.1906 | ns        |
| stage1_deadtime      | delay_ms            | resilient   |  30 |      0.8035 |      0      | ***     |         0.7006 |       0      | ***       |
| stage2_jitter        | jitter_ms           | discrete    |  18 |     -0.4086 |      0.0923 | ns      |        -0.4721 |       0.0479 | *         |
| stage2_jitter        | jitter_ms           | smith       |  18 |     -0.2214 |      0.3774 | ns      |        -0.1443 |       0.5679 | ns        |
| stage2_jitter        | jitter_ms           | resilient   |  18 |     -0.6794 |      0.0019 | **      |        -0.7738 |       0.0002 | ***       |
| stage3_burst_loss    | loss_pct            | discrete    |  10 |      0.0179 |      0.9609 | ns      |         0.3693 |       0.2936 | ns        |
| stage3_burst_loss    | loss_pct            | smith       |  18 |      0.3009 |      0.225  | ns      |         0.2127 |       0.3968 | ns        |
| stage3_burst_loss    | loss_pct            | resilient   |   7 |      0.3526 |      0.4379 | ns      |         0      |       1      | ns        |
| stage4_cross_traffic | adversary_rate_kbps | discrete    |   9 |     -0.1814 |      0.6405 | ns      |        -0.0773 |       0.8433 | ns        |
| stage4_cross_traffic | adversary_rate_kbps | smith       |   6 |      0.5927 |      0.215  | ns      |         0.6179 |       0.1911 | ns        |
| stage4_cross_traffic | adversary_rate_kbps | resilient   |   5 |      0.5597 |      0.3266 | ns      |         0.2052 |       0.7406 | ns        |