# RiskMesh-Bench across datasets, capacity `tight`

Each cell: mean ± sd [95% interval] over the dataset's scored seeds (seeds 1-30). `-` means the detector was not run or not available there.

## Ring recovery (%)

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 59.5 ± 9.2 [56.0, 63.0] | 19.7 ± 4.7 [17.9, 21.5] | 64.6 ± 3.5 [63.4, 65.9] | 57.3 ± 4.4 [55.7, 59.0] |
| edge_sgc:pooled_only | 60.2 ± 7.8 [57.2, 63.2] | 22.0 ± 3.7 [20.7, 23.4] | 63.8 ± 3.8 [62.4, 65.2] | 56.5 ± 4.0 [55.0, 57.9] |
| edge_sgc:untyped | 59.3 ± 10.0 [55.5, 63.1] | 22.2 ± 3.4 [20.9, 23.4] | 64.9 ± 3.4 [63.6, 66.2] | 57.5 ± 4.1 [56.0, 59.0] |
| hand_weighted | 57.6 ± 7.0 [54.9, 60.3] | 28.8 ± 3.1 [27.7, 30.0] | 57.9 ± 3.5 [56.6, 59.2] | 51.7 ± 3.0 [50.6, 52.9] |
| logistic_regression | 57.6 ± 8.1 [54.5, 60.7] | 14.8 ± 4.4 [13.1, 16.5] | 62.1 ± 3.5 [60.8, 63.4] | 56.9 ± 2.5 [56.0, 57.9] |
| random | 14.1 ± 6.8 [11.5, 16.7] | 14.9 ± 2.2 [14.1, 15.8] | 14.5 ± 2.1 [13.7, 15.2] | 15.4 ± 2.2 [14.6, 16.3] |
| single:device_sharing | - | - | - | - |
| subgraph_wl | 42.9 ± 13.9 [37.6, 48.2] | 52.7 ± 2.9 [51.6, 53.8] | 49.6 ± 4.0 [48.1, 51.1] | 50.2 ± 3.8 [48.8, 51.6] |
| subgraph_wl:structure_only | 22.1 ± 11.0 [17.9, 26.4] | 45.8 ± 4.7 [44.0, 47.6] | 53.5 ± 3.5 [52.2, 54.8] | 50.7 ± 3.8 [49.3, 52.1] |
| transaction_level | 49.3 ± 8.7 [46.0, 52.6] | 41.3 ± 2.7 [40.3, 42.4] | 51.1 ± 4.0 [49.7, 52.6] | 49.2 ± 3.5 [47.9, 50.5] |
| xgboost | 58.3 ± 9.0 [54.9, 61.7] | 14.3 ± 6.2 [11.5, 17.1] | 64.3 ± 3.6 [62.8, 65.8] | 56.1 ± 3.3 [54.7, 57.5] |

## PR-AUC

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 0.983 ± 0.017 [0.977, 0.990] | 0.945 ± 0.017 [0.939, 0.952] | 0.996 ± 0.002 [0.995, 0.997] | 0.997 ± 0.002 [0.996, 0.998] |
| edge_sgc:pooled_only | 0.963 ± 0.021 [0.955, 0.971] | 0.850 ± 0.026 [0.840, 0.860] | 0.973 ± 0.009 [0.969, 0.976] | 0.976 ± 0.008 [0.973, 0.979] |
| edge_sgc:untyped | 0.960 ± 0.028 [0.949, 0.971] | 0.878 ± 0.024 [0.869, 0.886] | 0.979 ± 0.008 [0.976, 0.982] | 0.981 ± 0.006 [0.978, 0.983] |
| hand_weighted | 0.915 ± 0.043 [0.899, 0.931] | 0.766 ± 0.017 [0.759, 0.772] | 0.917 ± 0.012 [0.912, 0.921] | 0.905 ± 0.010 [0.901, 0.909] |
| logistic_regression | 0.922 ± 0.039 [0.907, 0.937] | 0.737 ± 0.030 [0.725, 0.748] | 0.953 ± 0.009 [0.950, 0.956] | 0.935 ± 0.007 [0.932, 0.937] |
| random | 0.261 ± 0.065 [0.236, 0.285] | 0.265 ± 0.016 [0.259, 0.271] | 0.221 ± 0.015 [0.216, 0.227] | 0.264 ± 0.016 [0.258, 0.270] |
| single:device_sharing | - | - | - | - |
| subgraph_wl | 0.791 ± 0.078 [0.762, 0.821] | 0.896 ± 0.017 [0.890, 0.903] | 0.847 ± 0.022 [0.838, 0.855] | 0.885 ± 0.018 [0.878, 0.891] |
| subgraph_wl:structure_only | 0.454 ± 0.060 [0.430, 0.477] | 0.740 ± 0.021 [0.732, 0.748] | 0.730 ± 0.018 [0.723, 0.737] | 0.779 ± 0.015 [0.773, 0.784] |
| transaction_level | 0.863 ± 0.054 [0.843, 0.884] | 0.828 ± 0.015 [0.823, 0.834] | 0.864 ± 0.017 [0.857, 0.870] | 0.882 ± 0.013 [0.878, 0.887] |
| xgboost | 0.950 ± 0.037 [0.936, 0.964] | 0.878 ± 0.040 [0.860, 0.896] | 0.994 ± 0.003 [0.993, 0.996] | 0.981 ± 0.013 [0.976, 0.987] |

## Shipped by the validation-loss rule

| dataset | shipped |
|---|---|
| synthetic | edge_sgc |
| synthetic-drift-medium | edge_sgc:untyped |
| synthetic-medium | edge_sgc |
| synthetic-v2-medium | edge_sgc |

## Waiting on data

These real datasets have adapters and fixture tests but no results yet, because their files need a manual download: IBM AML HI-Small, IBM AML LI-Small, Elliptic2.

## Paired differences in ring recovery, capacity `tight`

Each cell: mean difference in points [95% interval], then wins-losses-ties over seeds where both detectors scored. An interval that crosses 0 is not a difference.

| comparison | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc − xgboost | +1.2 [-3.1, +5.5] 14-11-4 | +5.8 [+2.3, +9.3] 18-3-0 | +0.5 [-0.8, +1.7] 12-13-0 | +1.7 [-0.1, +3.5] 15-8-1 |
| edge_sgc:pooled_only − xgboost | +1.9 [-2.6, +6.4] 13-9-7 | +8.5 [+5.2, +11.9] 19-2-0 | -0.4 [-1.6, +0.8] 12-11-2 | +0.3 [-1.0, +1.7] 11-11-2 |
| edge_sgc − edge_sgc:pooled_only | -0.7 [-4.1, +2.7] 14-10-5 | -2.3 [-4.1, -0.6] 7-23-0 | +0.9 [-0.4, +2.1] 17-11-2 | +0.9 [-0.3, +2.1] 17-11-2 |
| edge_sgc − edge_sgc:untyped | +0.2 [-3.9, +4.3] 13-8-8 | -2.5 [-4.1, -0.9] 7-22-1 | -0.3 [-1.3, +0.7] 11-17-2 | -0.2 [-1.4, +1.1] 13-15-2 |
| subgraph_wl − xgboost | -15.3 [-21.2, -9.5] 3-23-3 | +38.4 [+35.3, +41.6] 21-0-0 | -14.6 [-16.4, -12.7] 0-25-0 | -5.9 [-7.5, -4.3] 2-22-0 |
| subgraph_wl − subgraph_wl:structure_only | +20.2 [+13.9, +26.4] 25-3-0 | +6.9 [+5.2, +8.7] 29-1-0 | -3.9 [-5.8, -2.0] 5-24-1 | -0.5 [-2.5, +1.5] 14-16-0 |

# RiskMesh-Bench across datasets, capacity `normal`

Each cell: mean ± sd [95% interval] over the dataset's scored seeds (seeds 1-30). `-` means the detector was not run or not available there.

## Ring recovery (%)

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 71.4 ± 6.9 [68.7, 74.0] | 65.0 ± 3.9 [63.6, 66.5] | 75.0 ± 1.8 [74.3, 75.7] | 80.7 ± 1.6 [80.1, 81.3] |
| edge_sgc:pooled_only | 70.0 ± 6.1 [67.7, 72.3] | 56.1 ± 4.3 [54.5, 57.7] | 73.8 ± 2.1 [73.0, 74.5] | 78.0 ± 1.8 [77.3, 78.7] |
| edge_sgc:untyped | 69.5 ± 6.0 [67.2, 71.8] | 60.2 ± 3.7 [58.8, 61.5] | 74.2 ± 2.0 [73.5, 75.0] | 78.8 ± 1.7 [78.1, 79.4] |
| hand_weighted | 64.1 ± 7.6 [61.3, 67.0] | 48.4 ± 6.4 [46.0, 50.8] | 67.5 ± 2.5 [66.5, 68.4] | 66.5 ± 3.0 [65.4, 67.6] |
| logistic_regression | 62.9 ± 8.0 [59.9, 66.0] | 46.6 ± 3.1 [45.4, 47.8] | 71.3 ± 2.2 [70.5, 72.1] | 71.1 ± 2.1 [70.4, 71.9] |
| random | 21.7 ± 5.6 [19.6, 23.8] | 21.9 ± 2.7 [20.9, 22.9] | 20.9 ± 3.0 [19.8, 22.1] | 22.5 ± 2.8 [21.5, 23.6] |
| single:device_sharing | 25.0 ± 0.0 [25.0, 25.0] | - | - | - |
| subgraph_wl | 58.3 ± 9.5 [54.7, 61.9] | 67.5 ± 3.1 [66.3, 68.6] | 64.0 ± 3.0 [62.8, 65.1] | 67.5 ± 2.8 [66.4, 68.5] |
| subgraph_wl:structure_only | 28.3 ± 10.5 [24.3, 32.3] | 55.5 ± 4.1 [53.9, 57.0] | 56.9 ± 5.0 [55.0, 58.7] | 61.4 ± 4.5 [59.7, 63.1] |
| transaction_level | 61.0 ± 7.4 [58.2, 63.8] | 57.1 ± 2.8 [56.0, 58.1] | 63.6 ± 2.7 [62.6, 64.6] | 63.5 ± 2.2 [62.7, 64.3] |
| xgboost | 66.6 ± 8.7 [63.3, 69.8] | 58.3 ± 3.5 [57.0, 59.5] | 74.4 ± 2.1 [73.6, 75.1] | 78.0 ± 2.1 [77.2, 78.8] |

## PR-AUC

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 0.983 ± 0.017 [0.977, 0.990] | 0.945 ± 0.017 [0.939, 0.952] | 0.996 ± 0.002 [0.995, 0.997] | 0.997 ± 0.002 [0.996, 0.998] |
| edge_sgc:pooled_only | 0.963 ± 0.021 [0.955, 0.971] | 0.850 ± 0.026 [0.840, 0.860] | 0.973 ± 0.009 [0.969, 0.976] | 0.976 ± 0.008 [0.973, 0.979] |
| edge_sgc:untyped | 0.960 ± 0.028 [0.949, 0.971] | 0.878 ± 0.024 [0.869, 0.886] | 0.979 ± 0.008 [0.976, 0.982] | 0.981 ± 0.006 [0.978, 0.983] |
| hand_weighted | 0.915 ± 0.043 [0.899, 0.931] | 0.766 ± 0.017 [0.759, 0.772] | 0.917 ± 0.012 [0.912, 0.921] | 0.905 ± 0.010 [0.901, 0.909] |
| logistic_regression | 0.922 ± 0.039 [0.907, 0.937] | 0.737 ± 0.030 [0.725, 0.748] | 0.953 ± 0.009 [0.950, 0.956] | 0.935 ± 0.007 [0.932, 0.937] |
| random | 0.261 ± 0.065 [0.236, 0.285] | 0.265 ± 0.016 [0.259, 0.271] | 0.221 ± 0.015 [0.216, 0.227] | 0.264 ± 0.016 [0.258, 0.270] |
| single:device_sharing | 0.408 ± 0.000 [0.408, 0.408] | - | - | - |
| subgraph_wl | 0.791 ± 0.078 [0.762, 0.821] | 0.896 ± 0.017 [0.890, 0.903] | 0.847 ± 0.022 [0.838, 0.855] | 0.885 ± 0.018 [0.878, 0.891] |
| subgraph_wl:structure_only | 0.450 ± 0.062 [0.427, 0.474] | 0.740 ± 0.021 [0.732, 0.748] | 0.730 ± 0.018 [0.723, 0.737] | 0.779 ± 0.015 [0.773, 0.784] |
| transaction_level | 0.863 ± 0.054 [0.843, 0.884] | 0.828 ± 0.015 [0.823, 0.834] | 0.864 ± 0.017 [0.857, 0.870] | 0.882 ± 0.013 [0.878, 0.887] |
| xgboost | 0.950 ± 0.040 [0.935, 0.965] | 0.892 ± 0.021 [0.884, 0.900] | 0.993 ± 0.005 [0.991, 0.995] | 0.987 ± 0.004 [0.985, 0.988] |

## Shipped by the validation-loss rule

| dataset | shipped |
|---|---|
| synthetic | edge_sgc |
| synthetic-drift-medium | edge_sgc |
| synthetic-medium | edge_sgc |
| synthetic-v2-medium | edge_sgc |

## Waiting on data

These real datasets have adapters and fixture tests but no results yet, because their files need a manual download: IBM AML HI-Small, IBM AML LI-Small, Elliptic2.

## Paired differences in ring recovery, capacity `normal`

Each cell: mean difference in points [95% interval], then wins-losses-ties over seeds where both detectors scored. An interval that crosses 0 is not a difference.

| comparison | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc − xgboost | +4.8 [+1.6, +8.0] 18-3-8 | +6.8 [+5.3, +8.3] 29-1-0 | +0.7 [+0.3, +1.0] 17-4-9 | +2.7 [+2.2, +3.2] 28-0-2 |
| edge_sgc:pooled_only − xgboost | +3.4 [+0.4, +6.5] 15-4-10 | -2.2 [-4.0, -0.4] 7-22-1 | -0.6 [-1.2, -0.0] 10-19-1 | -0.0 [-0.5, +0.5] 11-16-3 |
| edge_sgc − edge_sgc:pooled_only | +1.4 [-0.7, +3.5] 12-5-12 | +9.0 [+7.3, +10.6] 30-0-0 | +1.3 [+0.8, +1.7] 24-2-4 | +2.7 [+2.2, +3.2] 29-1-0 |
| edge_sgc − edge_sgc:untyped | +1.9 [-0.1, +3.9] 15-4-10 | +4.9 [+3.3, +6.5] 25-4-1 | +0.8 [+0.4, +1.2] 19-3-8 | +1.9 [+1.5, +2.3] 28-0-2 |
| subgraph_wl − xgboost | -8.3 [-12.0, -4.5] 5-20-4 | +9.2 [+7.9, +10.6] 30-0-0 | -10.4 [-11.3, -9.5] 0-30-0 | -10.5 [-11.5, -9.6] 0-30-0 |
| subgraph_wl − subgraph_wl:structure_only | +30.0 [+24.3, +35.7] 26-0-3 | +12.0 [+10.5, +13.5] 30-0-0 | +7.1 [+5.2, +9.0] 28-1-1 | +6.1 [+4.2, +7.9] 28-1-1 |

# RiskMesh-Bench across datasets, capacity `generous`

Each cell: mean ± sd [95% interval] over the dataset's scored seeds (seeds 1-30). `-` means the detector was not run or not available there.

## Ring recovery (%)

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 71.4 ± 6.9 [68.7, 74.0] | 67.7 ± 4.6 [66.0, 69.4] | 75.1 ± 1.9 [74.4, 75.8] | 80.9 ± 1.5 [80.4, 81.5] |
| edge_sgc:pooled_only | 72.6 ± 5.6 [70.5, 74.7] | 74.2 ± 2.4 [73.3, 75.1] | 74.8 ± 1.8 [74.1, 75.5] | 80.6 ± 1.4 [80.1, 81.1] |
| edge_sgc:untyped | 72.1 ± 5.3 [70.1, 74.1] | 74.2 ± 3.0 [73.1, 75.3] | 74.8 ± 2.0 [74.1, 75.6] | 80.8 ± 1.5 [80.2, 81.3] |
| hand_weighted | 69.7 ± 7.3 [66.9, 72.4] | 68.8 ± 2.5 [67.9, 69.7] | 73.3 ± 2.1 [72.5, 74.1] | 77.4 ± 1.9 [76.7, 78.2] |
| logistic_regression | 71.0 ± 5.9 [68.8, 73.3] | 68.8 ± 2.5 [67.9, 69.8] | 74.2 ± 2.1 [73.4, 75.0] | 77.7 ± 1.9 [77.0, 78.5] |
| random | 33.8 ± 10.9 [29.6, 37.9] | 37.6 ± 3.2 [36.5, 38.8] | 36.2 ± 3.1 [35.0, 37.3] | 38.9 ± 3.0 [37.8, 40.1] |
| single:device_sharing | 34.0 ± 5.2 [32.0, 36.0] | 35.6 ± 1.7 [35.0, 36.2] | 35.4 ± 1.9 [34.7, 36.1] | 36.3 ± 1.5 [35.7, 36.8] |
| subgraph_wl | 62.2 ± 9.4 [58.7, 65.8] | 75.4 ± 2.4 [74.5, 76.2] | 70.8 ± 2.8 [69.8, 71.9] | 77.5 ± 1.9 [76.8, 78.2] |
| subgraph_wl:structure_only | 47.4 ± 10.2 [43.5, 51.3] | 69.4 ± 3.7 [68.0, 70.8] | 74.3 ± 2.7 [73.3, 75.3] | 75.8 ± 2.6 [74.8, 76.8] |
| transaction_level | 68.3 ± 8.5 [65.1, 71.5] | 66.7 ± 2.5 [65.8, 67.7] | 73.5 ± 2.4 [72.6, 74.4] | 76.7 ± 1.8 [76.0, 77.3] |
| xgboost | 71.2 ± 5.8 [69.0, 73.4] | 69.0 ± 4.8 [67.2, 70.8] | 74.5 ± 2.0 [73.7, 75.2] | 80.3 ± 1.9 [79.6, 81.0] |

## PR-AUC

| detector | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc | 0.983 ± 0.017 [0.977, 0.990] | 0.945 ± 0.017 [0.939, 0.952] | 0.996 ± 0.002 [0.995, 0.997] | 0.997 ± 0.002 [0.996, 0.998] |
| edge_sgc:pooled_only | 0.963 ± 0.021 [0.955, 0.971] | 0.850 ± 0.026 [0.840, 0.860] | 0.973 ± 0.009 [0.969, 0.976] | 0.976 ± 0.008 [0.973, 0.979] |
| edge_sgc:untyped | 0.960 ± 0.028 [0.949, 0.971] | 0.878 ± 0.024 [0.869, 0.886] | 0.979 ± 0.008 [0.976, 0.982] | 0.981 ± 0.006 [0.978, 0.983] |
| hand_weighted | 0.915 ± 0.043 [0.899, 0.931] | 0.766 ± 0.017 [0.759, 0.772] | 0.917 ± 0.012 [0.912, 0.921] | 0.905 ± 0.010 [0.901, 0.909] |
| logistic_regression | 0.922 ± 0.039 [0.907, 0.937] | 0.737 ± 0.030 [0.725, 0.748] | 0.953 ± 0.009 [0.950, 0.956] | 0.935 ± 0.007 [0.932, 0.937] |
| random | 0.261 ± 0.065 [0.236, 0.285] | 0.265 ± 0.016 [0.259, 0.271] | 0.221 ± 0.015 [0.216, 0.227] | 0.264 ± 0.016 [0.258, 0.270] |
| single:device_sharing | 0.336 ± 0.030 [0.324, 0.347] | 0.363 ± 0.008 [0.360, 0.366] | 0.339 ± 0.009 [0.335, 0.342] | 0.357 ± 0.007 [0.355, 0.360] |
| subgraph_wl | 0.791 ± 0.078 [0.762, 0.821] | 0.896 ± 0.017 [0.890, 0.903] | 0.847 ± 0.022 [0.838, 0.855] | 0.885 ± 0.018 [0.878, 0.891] |
| subgraph_wl:structure_only | 0.450 ± 0.062 [0.427, 0.474] | 0.740 ± 0.021 [0.732, 0.748] | 0.730 ± 0.018 [0.723, 0.737] | 0.779 ± 0.015 [0.773, 0.784] |
| transaction_level | 0.863 ± 0.054 [0.843, 0.884] | 0.828 ± 0.015 [0.823, 0.834] | 0.864 ± 0.017 [0.857, 0.870] | 0.882 ± 0.013 [0.878, 0.887] |
| xgboost | 0.945 ± 0.041 [0.930, 0.961] | 0.892 ± 0.023 [0.883, 0.900] | 0.993 ± 0.005 [0.991, 0.995] | 0.986 ± 0.008 [0.982, 0.989] |

## Shipped by the validation-loss rule

| dataset | shipped |
|---|---|
| synthetic | edge_sgc |
| synthetic-drift-medium | edge_sgc |
| synthetic-medium | edge_sgc |
| synthetic-v2-medium | edge_sgc |

## Waiting on data

These real datasets have adapters and fixture tests but no results yet, because their files need a manual download: IBM AML HI-Small, IBM AML LI-Small, Elliptic2.

## Paired differences in ring recovery, capacity `generous`

Each cell: mean difference in points [95% interval], then wins-losses-ties over seeds where both detectors scored. An interval that crosses 0 is not a difference.

| comparison | synthetic | synthetic-drift-medium | synthetic-medium | synthetic-v2-medium |
|---|---|---|---|---|
| edge_sgc − xgboost | +0.2 [-2.1, +2.4] 7-5-17 | -1.3 [-3.7, +1.0] 10-18-2 | +0.6 [+0.2, +0.9] 19-4-7 | +0.6 [+0.3, +1.0] 19-3-8 |
| edge_sgc:pooled_only − xgboost | +1.4 [-0.1, +2.9] 9-2-18 | +5.2 [+3.3, +7.1] 25-3-2 | +0.4 [-0.0, +0.7] 15-9-6 | +0.3 [-0.1, +0.7] 16-9-5 |
| edge_sgc − edge_sgc:pooled_only | -1.2 [-2.6, +0.2] 2-7-20 | -6.6 [-8.5, -4.6] 2-28-0 | +0.2 [-0.0, +0.5] 13-5-12 | +0.3 [+0.1, +0.6] 17-3-10 |
| edge_sgc − edge_sgc:untyped | -0.7 [-2.3, +0.9] 5-7-17 | -6.5 [-8.4, -4.7] 4-26-0 | +0.2 [-0.1, +0.5] 10-7-13 | +0.2 [-0.1, +0.4] 14-6-10 |
| subgraph_wl − xgboost | -9.0 [-11.9, -6.1] 2-24-3 | +6.4 [+4.5, +8.2] 28-2-0 | -3.6 [-4.4, -2.9] 1-29-0 | -2.8 [-3.4, -2.2] 0-29-1 |
| subgraph_wl − subgraph_wl:structure_only | +14.8 [+9.8, +19.8] 23-3-3 | +5.9 [+4.7, +7.2] 30-0-0 | -3.4 [-4.3, -2.5] 1-26-3 | +1.7 [+0.8, +2.6] 25-5-0 |
