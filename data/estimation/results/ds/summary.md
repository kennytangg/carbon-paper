## Calibration (REAL, Planetary Computer)

309 tasks, 8 workers, makespan 2041.0 s, done 309, failed 0

| sensor | n | mean s | median s | p90 s | max s | median warm | median cold | cold-warm (95% CI) |
|---|---|---|---|---|---|---|---|---|
| landsat | 72 | 36.259 | 38.783 | 61.583 | 79.302 | 25.423 (43) | 49.352 (29) | 23.929 [7.043, 32.817] |
| palsar | 72 | 9.183 | 6.632 | 21.754 | 35.078 | 0.459 (43) | 13.088 (29) | 12.629 [6.892, 18.865] |
| s1 | 72 | 87.548 | 0.468 | 238.878 | 363.623 | 0.468 (42) | 17.83 (30) | 17.362 [-125.781, 156.534] |
| s2 | 21 | 191.952 | 198.085 | 292.12 | 306.161 | 198.085 (11) | 189.797 (10) | -8.288 [-67.802, 113.705] |
| static | 72 | 34.76 | 32.816 | 74.731 | 122.464 | 1.688 (43) | 50.492 (29) | 48.804 [16.512, 53.035] |

## E1 scheduling (TRACE, durations x0.002)

| workers | policy | n | makespan s | throughput t/s | lambda busy | scene hit | steals | stolen tasks |
|---|---|---|---|---|---|---|---|---|
| 4 | affinity | 5 | 51.30 +/- 1.63 | 40.0 +/- 1.2 | 1.004 +/- 0.002 | 0.864 +/- 0.002 | 10.4 +/- 1.5 | 677 +/- 32 |
| 4 | affinity:bucket | 5 | 52.03 +/- 1.50 | 39.5 +/- 1.1 | 1.004 +/- 0.002 | 0.865 +/- 0.001 | 15.0 +/- 2.4 | 817 +/- 64 |
| 4 | lpt | 5 | 54.09 +/- 2.05 | 38.0 +/- 1.4 | 1.058 +/- 0.012 | 0.873 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 4 | queue | 5 | 53.62 +/- 1.56 | 38.3 +/- 1.1 | 1.005 +/- 0.003 | 0.685 +/- 0.005 | 0.0 +/- 0.0 | 0 +/- 0 |
| 4 | ring | 5 | 87.49 +/- 3.37 | 23.5 +/- 0.9 | 1.708 +/- 0.049 | 0.873 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 4 | tile | 5 | 87.21 +/- 3.12 | 23.6 +/- 0.9 | 1.708 +/- 0.049 | 0.873 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 8 | affinity | 5 | 25.93 +/- 0.80 | 79.2 +/- 2.4 | 1.008 +/- 0.004 | 0.851 +/- 0.003 | 19.4 +/- 3.0 | 616 +/- 20 |
| 8 | affinity:bucket | 5 | 26.23 +/- 0.72 | 78.3 +/- 2.1 | 1.014 +/- 0.003 | 0.860 +/- 0.002 | 27.8 +/- 3.3 | 592 +/- 18 |
| 8 | lpt | 5 | 27.63 +/- 1.20 | 74.4 +/- 3.3 | 1.083 +/- 0.031 | 0.871 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 8 | queue | 5 | 27.84 +/- 0.82 | 73.8 +/- 2.2 | 1.012 +/- 0.004 | 0.567 +/- 0.005 | 0.0 +/- 0.0 | 0 +/- 0 |
| 8 | ring | 5 | 62.68 +/- 2.63 | 32.8 +/- 1.4 | 2.451 +/- 0.072 | 0.871 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 8 | tile | 5 | 79.38 +/- 3.58 | 25.9 +/- 1.2 | 3.110 +/- 0.119 | 0.873 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 16 | affinity | 5 | 13.17 +/- 0.33 | 155.9 +/- 3.8 | 1.018 +/- 0.003 | 0.829 +/- 0.003 | 34.4 +/- 1.9 | 700 +/- 16 |
| 16 | affinity:bucket | 5 | 13.33 +/- 0.35 | 154.0 +/- 3.9 | 1.020 +/- 0.005 | 0.837 +/- 0.003 | 43.0 +/- 2.9 | 748 +/- 46 |
| 16 | lpt | 5 | 15.04 +/- 0.64 | 136.6 +/- 5.8 | 1.173 +/- 0.028 | 0.863 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 16 | queue | 5 | 14.56 +/- 0.50 | 141.1 +/- 4.6 | 1.028 +/- 0.013 | 0.440 +/- 0.005 | 0.0 +/- 0.0 | 0 +/- 0 |
| 16 | ring | 5 | 33.04 +/- 0.72 | 62.1 +/- 1.4 | 2.588 +/- 0.080 | 0.867 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |
| 16 | tile | 5 | 66.86 +/- 1.68 | 30.7 +/- 0.8 | 5.224 +/- 0.178 | 0.873 +/- 0.000 | 0.0 +/- 0.0 | 0 +/- 0 |

Paired by trial (same seed, same task sizes): makespan(policy) / makespan(affinity)

| workers | policy | n | ratio |
|---|---|---|---|
| 4 | affinity:bucket | 5 | 1.014 +/- 0.004 |
| 4 | lpt | 5 | 1.054 +/- 0.015 |
| 4 | queue | 5 | 1.045 +/- 0.006 |
| 4 | ring | 5 | 1.706 +/- 0.053 |
| 4 | tile | 5 | 1.700 +/- 0.048 |
| 8 | affinity:bucket | 5 | 1.012 +/- 0.010 |
| 8 | lpt | 5 | 1.065 +/- 0.027 |
| 8 | queue | 5 | 1.074 +/- 0.011 |
| 8 | ring | 5 | 2.417 +/- 0.061 |
| 8 | tile | 5 | 3.062 +/- 0.120 |
| 16 | affinity:bucket | 5 | 1.012 +/- 0.003 |
| 16 | lpt | 5 | 1.142 +/- 0.032 |
| 16 | queue | 5 | 1.105 +/- 0.013 |
| 16 | ring | 5 | 2.510 +/- 0.071 |
| 16 | tile | 5 | 5.078 +/- 0.150 |

## E3 scaling (TRACE, durations x0.002)

| policy | workers | n | makespan s | speedup | efficiency | Karp-Flatt | makespan/LB | LPT bound | list bound |
|---|---|---|---|---|---|---|---|---|---|
| affinity | 1 | 5 | 207.51 +/- 6.30 | 1.0 | 1.0 | None | 1.015 +/- 0.007 | 1.0 | 1.0 |
| affinity | 2 | 5 | 104.07 +/- 3.14 | 1.994 | 0.997 | 0.003 | 1.017 +/- 0.006 | 1.1667 | 1.5 |
| affinity | 4 | 5 | 52.16 +/- 1.59 | 3.978 | 0.995 | 0.0018 | 1.019 +/- 0.005 | 1.25 | 1.75 |
| affinity | 8 | 5 | 26.32 +/- 0.87 | 7.884 | 0.986 | 0.0021 | 1.024 +/- 0.010 | 1.2917 | 1.875 |
| affinity | 16 | 5 | 13.41 +/- 0.38 | 15.471 | 0.967 | 0.0023 | 1.039 +/- 0.006 | 1.3125 | 1.9375 |
| affinity | 32 | 5 | 6.97 +/- 0.25 | 29.771 | 0.93 | 0.0024 | 1.068 +/- 0.018 | 1.3229 | 1.9688 |
| affinity | Amdahl fit | | serial fraction 0.00241 | rmse 0.0157 | | | | | |
| lpt | 1 | 5 | 208.04 +/- 6.49 | 1.0 | 1.0 | None | 1.018 +/- 0.007 | 1.0 | 1.0 |
| lpt | 2 | 5 | 107.09 +/- 3.65 | 1.943 | 0.971 | 0.0295 | 1.048 +/- 0.010 | 1.1667 | 1.5 |
| lpt | 4 | 5 | 54.39 +/- 3.20 | 3.825 | 0.956 | 0.0153 | 1.063 +/- 0.030 | 1.25 | 1.75 |
| lpt | 8 | 5 | 28.70 +/- 1.15 | 7.248 | 0.906 | 0.0148 | 1.123 +/- 0.017 | 1.2917 | 1.875 |
| lpt | 16 | 5 | 15.81 +/- 1.24 | 13.16 | 0.823 | 0.0144 | 1.234 +/- 0.075 | 1.3125 | 1.9375 |
| lpt | 32 | 5 | 10.31 +/- 1.19 | 20.187 | 0.631 | 0.0189 | 1.605 +/- 0.204 | 1.3229 | 1.9688 |
| lpt | Amdahl fit | | serial fraction 0.01828 | rmse 0.2989 | | | | | |
| queue | 1 | 5 | 208.32 +/- 6.72 | 1.0 | 1.0 | None | 1.016 +/- 0.005 | 1.0 | 1.0 |
| queue | 2 | 5 | 105.95 +/- 3.24 | 1.966 | 0.983 | 0.0172 | 1.014 +/- 0.004 | 1.1667 | 1.5 |
| queue | 4 | 5 | 54.52 +/- 1.64 | 3.821 | 0.955 | 0.0156 | 1.020 +/- 0.005 | 1.25 | 1.75 |
| queue | 8 | 5 | 28.17 +/- 0.80 | 7.395 | 0.924 | 0.0117 | 1.024 +/- 0.009 | 1.2917 | 1.875 |
| queue | 16 | 5 | 14.66 +/- 0.37 | 14.207 | 0.888 | 0.0084 | 1.038 +/- 0.004 | 1.3125 | 1.9375 |
| queue | 32 | 5 | 7.68 +/- 0.16 | 27.113 | 0.847 | 0.0058 | 1.058 +/- 0.010 | 1.3229 | 1.9688 |
| queue | Amdahl fit | | serial fraction 0.00603 | rmse 0.2576 | | | | | |

## E3 confirmatory (REAL API, 101 tasks)

| workers | policy | n | makespan s | throughput t/s | mean task s | longest task s | lambda busy | scene hit | failed |
|---|---|---|---|---|---|---|---|---|---|
| 8 | affinity | 3 | 684.6 +/- 80.5 | 0.147 +/- 0.018 | 41.7 +/- 9.5 | 282.6 +/- 109.2 | 1.181 +/- 0.081 | 0.357 +/- 0.011 | 1.0 +/- 0.0 |
| 8 | lpt | 3 | 1119.6 +/- 339.9 | 0.093 +/- 0.026 | 44.0 +/- 10.5 | 547.9 +/- 512.0 | 1.621 +/- 0.266 | 0.414 +/- 0.006 | 2.7 +/- 2.9 |
| 32 | affinity | 3 | 709.9 +/- 89.8 | 0.142 +/- 0.018 | 159.0 +/- 3.7 | 614.5 +/- 45.8 | 1.366 +/- 0.106 | 0.010 +/- 0.010 | 1.3 +/- 0.6 |
| 32 | lpt | 3 | 1300.3 +/- 369.2 | 0.081 +/- 0.021 | 101.1 +/- 4.5 | 424.6 +/- 112.3 | 3.911 +/- 1.145 | 0.170 +/- 0.000 | 1.0 +/- 0.0 |

## E2 faults: procs (TRACE x0.002, SIGKILL (Popen.kill), 16 workers)

| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | coord downtime s | replay s | dup exec | dup done | bit-identical |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| affinity | kill1 | None | batch | 5 | 13.98 +/- 0.24 | 0.47 +/- 0.14 | 3.5 +/- 1.1 | 0.904 +/- 0.069 | 1.139 +/- 0.232 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill25 | None | batch | 5 | 15.82 +/- 0.33 | 2.31 +/- 0.35 | 17.1 +/- 2.8 | 0.960 +/- 0.062 | 1.328 +/- 0.868 | n/a | n/a | 4.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | None | batch | 5 | 13.51 +/- 0.21 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| lpt | kill1 | None | batch | 5 | 17.44 +/- 2.27 | 1.89 +/- 2.53 | 12.5 +/- 16.5 | 0.930 +/- 0.090 | 1.021 +/- 0.090 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| lpt | kill25 | None | batch | 5 | 20.63 +/- 1.96 | 5.08 +/- 1.95 | 32.9 +/- 13.4 | 0.928 +/- 0.089 | 1.103 +/- 0.227 | n/a | n/a | 4.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| lpt | none | None | batch | 5 | 15.55 +/- 0.93 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| queue | kill1 | None | batch | 5 | 15.26 +/- 0.29 | 0.55 +/- 0.12 | 3.7 +/- 0.8 | 0.946 +/- 0.056 | 0.953 +/- 0.057 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| queue | kill25 | None | batch | 5 | 16.74 +/- 0.46 | 2.03 +/- 0.29 | 13.8 +/- 1.9 | 0.948 +/- 0.065 | 0.957 +/- 0.066 | n/a | n/a | 4.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| queue | none | None | batch | 5 | 14.71 +/- 0.23 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |

## E2 faults: docker (TRACE x0.002, docker kill (SIGKILL), 16 workers)

| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | coord downtime s | replay s | dup exec | dup done | bit-identical |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| affinity | coord | None | batch | 5 | 14.48 +/- 0.16 | 0.99 +/- 0.11 | 7.3 +/- 0.9 | n/a | n/a | 0.952 +/- 0.021 | 0.059 +/- 0.003 | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill1 | None | batch | 5 | 13.94 +/- 0.21 | 0.44 +/- 0.11 | 3.3 +/- 0.8 | 0.964 +/- 0.076 | 1.171 +/- 0.170 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill25 | None | batch | 5 | 15.83 +/- 0.33 | 2.34 +/- 0.37 | 17.3 +/- 2.9 | 0.976 +/- 0.070 | 1.355 +/- 0.871 | n/a | n/a | 4.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | None | batch | 5 | 13.49 +/- 0.21 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |

## E2 faults: coord (TRACE x0.002, SIGKILL (Popen.kill), 16 workers)

| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | coord downtime s | replay s | dup exec | dup done | bit-identical |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| affinity | coord | None | batch | 5 | 13.62 +/- 0.21 | 0.20 +/- 0.10 | 1.5 +/- 0.8 | n/a | n/a | 0.209 +/- 0.017 | 0.041 +/- 0.003 | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | None | batch | 5 | 13.42 +/- 0.22 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |

## E2 faults: ttl (TRACE x0.002, SIGKILL (Popen.kill), 16 workers)

| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | coord downtime s | replay s | dup exec | dup done | bit-identical |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| affinity | kill1 | 0.5 | batch | 5 | 14.04 +/- 0.30 | 0.56 +/- 0.15 | 4.2 +/- 1.1 | 0.444 +/- 0.045 | 0.644 +/- 0.169 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | 0.5 | batch | 5 | 13.48 +/- 0.22 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill1 | 1.0 | batch | 5 | 14.05 +/- 0.29 | 0.65 +/- 0.19 | 4.9 +/- 1.5 | 0.969 +/- 0.076 | 1.094 +/- 0.146 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | 1.0 | batch | 5 | 13.40 +/- 0.27 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill1 | 2.0 | batch | 5 | 14.02 +/- 0.17 | 0.57 +/- 0.17 | 4.3 +/- 1.3 | 1.829 +/- 0.127 | 2.025 +/- 0.182 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | 2.0 | batch | 5 | 13.45 +/- 0.20 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | kill1 | 4.0 | batch | 5 | 14.04 +/- 0.20 | 0.54 +/- 0.16 | 4.0 +/- 1.2 | 3.866 +/- 0.175 | 3.947 +/- 0.102 | n/a | n/a | 1.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | 4.0 | batch | 5 | 13.49 +/- 0.17 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |

## E2 faults: fsync (TRACE x0.002, SIGKILL (Popen.kill), 16 workers)

| policy | scenario | ttl | fsync | n | makespan s | extra s | extra % | detect s | first re-lease s | coord downtime s | replay s | dup exec | dup done | bit-identical |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| affinity | none | None | always | 5 | 13.49 +/- 0.25 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | None | batch | 5 | 13.49 +/- 0.27 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |
| affinity | none | None | none | 5 | 13.40 +/- 0.20 | n/a | n/a | n/a | n/a | n/a | n/a | 0.0 +/- 0.0 | 0.0 +/- 0.0 | True (10260 tasks, 0 mismatches) |

## E4 multi-node (PC + laptop over Tailscale, TRACE)

| policy | n | tasks | makespan s | throughput t/s | lambda | done on PC | done on laptop | failed |
|---|---|---|---|---|---|---|---|---|
| affinity | 5 | 2052 | 28.67 +/- 0.69 | 71.60 +/- 1.71 | 1.061 +/- 0.008 | 1058 +/- 26 | 994 +/- 26 | 0 +/- 0 |
| queue | 5 | 2052 | 30.57 +/- 0.77 | 67.17 +/- 1.69 | 1.059 +/- 0.006 | 1132 +/- 37 | 920 +/- 37 | 0 +/- 0 |

## E4 multi-node (PC + laptop over Tailscale, REAL)

| policy | n | tasks | makespan s | throughput t/s | lambda | done on PC | done on laptop | failed |
|---|---|---|---|---|---|---|---|---|
| affinity | 1 | 104 | 659.71 +/- 0.00 | 0.16 +/- 0.00 | 1.239 +/- 0.000 | 49 +/- 0 | 54 +/- 0 | 1 +/- 0 |

## Trace model against the real runs (same task sets, makespan in unscaled seconds)

| task set | workers | policy | trace prediction (n=5) | real measured | trace / real |
|---|---|---|---|---|---|
| calibration | 8 | affinity | 2224 +/- 59 | 2041 +/- 0 (n=1) | 1.089 |
| e3_real | 8 | lpt | 997 +/- 30 | 1120 +/- 340 (n=3) | 0.891 |
| e3_real | 8 | affinity | 736 +/- 80 | 685 +/- 81 (n=3) | 1.076 |
| e3_real | 32 | lpt | 613 +/- 103 | 1300 +/- 369 (n=3) | 0.472 |
| e3_real | 32 | affinity | 320 +/- 19 | 710 +/- 90 (n=3) | 0.451 |

## docker compose deployment (TRACE x0.002, 16 worker containers, affinity)

3 runs: makespan 13.48 +/- 0.21 s, done 2052 +/- 0, failed 0 +/- 0

PC load while the experiments ran (408 samples, 12 CPUs): CPU utilisation 0.088 +/- 0.062 (max 0.4082), 1-min load average 1.49 +/- 1.34
