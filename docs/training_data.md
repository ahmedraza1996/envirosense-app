# Training data: how to organise a dataset

EnviroSense trains only on datasets a second person has approved. A dataset is a folder in the **xBD layout**, the layout the training script
(`src/seg_benchmark.py`) reads. Register it on **Training → Datasets**, either as a folder inside `data/` on the server or by uploading it as a
`.zip`, `.tar` or `.tar.gz` (up to 20 GB; unpacked into `data/uploads/<id>/`).

## Folder layout

```
my_dataset/                          <- register this folder (inside data/ on the server), or upload it as .zip / .tar.gz
├── train/                           <- training pairs (train and tier3 are trained on; 10% kept aside for validation)
│   ├── images/
│   │   ├── <id>_pre_disaster.png         before image, 1024 x 1024 px, RGB, about 0.3 to 0.8 m per pixel
│   │   └── <id>_post_disaster.png        after image of the same area, same size
│   ├── labels/
│   │   ├── <id>_pre_disaster.json        xBD label file: every building as a pixel polygon (features.xy[].wkt)
│   │   └── <id>_post_disaster.json       the same buildings with properties.subtype: no-damage | minor-damage | major-damage | destroyed
│   └── targets/                         (made by src/make_targets.py if missing)
│       ├── <id>_pre_disaster_target.png  mask: 0 = background, 1 = building
│       └── <id>_post_disaster_target.png mask: 0 = background, 1 no / 2 minor / 3 major / 4 destroyed
├── tier3/                           <- optional, more training pairs, same structure
├── test/                            <- scored after training, same structure (never trained on)
├── hold/                            <- scored after training, same structure (never trained on)
└── pair_splits.csv                  <- optional: pair_id, official_split, disaster, disaster_type, group, fold
                                        (without it, configs/pair_splits.csv of the project is used)
```

## Rules

- <id> is the same for a before image, its after image, their two label files and their two masks (for example hurricane-harvey_00000198).
- Every before image needs its after image and both label files, or the check fails and names the first pair that does not.
- The fine-tuning recipe needs the train, test and hold folders, the target masks for every pair, and every training pair listed in the pair-to-split file. The check lists what is missing.
- Images and labels follow the xBD dataset (xview2.org) exactly, so an xBD download can be registered as it is; masks are made from the labels with python src/make_targets.py.
- A feedback dataset (reviewed alerts) is made by the application and is used to check the model, not to train it.

## Datasheet

Before a dataset can be put forward for approval it needs a datasheet (after Gebru et al., *Datasheets for Datasets*):

- **composition** (required): What it contains (instances, splits, labels)
- **collection** (required): How and by whom it was collected, when and where
- **preprocessing**: What was done to it before use (cleaning, cropping, labelling)
- **uses** (required): What it may and may not be used for
- **limits** (required): Known gaps, biases and risks (regions, hazards or sensors under-represented)

## From registration to training

1. **Register** the folder (or upload the archive) with its source, licence and rights note. The application checks the layout above and
   fingerprints every file (a manifest hash).
2. **Write the datasheet.**
3. **Request approval.** A second person with the model approval permission approves it; whoever registered it cannot. The manifest is
   fixed at approval: if a file changes later, the dataset fails its next check and cannot be used.
4. **Request a training run** on the approved dataset with a recipe and settings within its limits; a second person approves it.
5. The **training runner** starts it when the GPU has room (at most 60% of one GPU), records every epoch, and scores the finished model on
   test and hold. It then appears in the **Model registry** as a candidate; releasing it is a separate approval.

## A short demonstration run

Set **Steps per epoch** (for example 300) and **Epochs** 2 to train on a subset: each epoch then uses 300 batches instead of every pair. With
a base run (for example `S_r34_paired_mis`) it continues from that model's last checkpoint (fine-tuning).

## Feedback datasets

**Training → Datasets → Build from reviewed alerts** exports every alert people confirmed, dismissed or retracted (outline, hazard, model,
decision and reason) to `data/feedback/<id>/` (`labels.csv`, `alerts.geojson`). It shows where the model was right and wrong in real use and is
used to check and calibrate it. It carries no building outlines, so it cannot be used to train.
