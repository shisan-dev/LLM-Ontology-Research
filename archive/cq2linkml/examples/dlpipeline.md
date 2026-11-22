# Example: deep learning pipeline provenance

This example text is in the same domain as the fusion-jena baseline
(DL pipeline provenance), so the generated template is comparable with the
baseline ontology (dlprov.ttl).

---

The raw data for the deep learning pipeline was collected from public datasets
hosted on Zenodo, supplemented by sensor recordings from field surveys. Image
files in JPEG format were annotated using bounding box annotation and instance
segmentation by three independent annotators.

Before training, the images were normalized and randomly split into training,
validation, and test sets with a 70/15/15 ratio. A convolutional neural network
was implemented in PyTorch and trained on NVIDIA A100 GPUs for 100 epochs,
using the Adam optimizer with learning rate 0.001 and dropout 0.3 for
regularization.

Model performance was evaluated with accuracy, precision, and recall on the
held-out test set. The trained model was serialized and deployed on AWS using
a Docker container. The code repository is available on GitHub and the
dataset on Zenodo; both are referenced in the final report.
