# Evaluation

See [measured report](REPORT.zh.md) and `results/` for actual metrics, confusion matrix, retrieval baselines and real provider/integration checks.

The CNN is an ImageNet ResNet18 fine-tuned end to end on all 101 Food-101 classes (`CNN/`, metrics in `results/cnn_test_metrics.json`); `results/cnn_metrics.json` is the older five-class frozen-backbone baseline. Independent official test membership is preserved. Retrieval results are synthetic known-positive reconstruction metrics, not a human-labeled relevance study. LLM/Diffusion checks measure technical behavior and document observed errors; independent quality ratings remain pending. Do not generalize these limited results to all foods or all users.
