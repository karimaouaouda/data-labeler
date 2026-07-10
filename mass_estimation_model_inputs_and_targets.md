# Mass-Estimation Model Inputs and Target Definition

This document defines the recommended input features, target columns, and non-training metadata for the mass-estimation stage of the Edge AI waste-characterization system.

The recommended method is a **hybrid residual regression model**:

```text
mass_base_g = selected_volume_cm3 × effective_density_g_cm3
correction_g = real_mass_g - mass_base_g
predicted_correction_g = model(features)
mass_pred_g = mass_base_g + predicted_correction_g
```

The model should learn:

```text
features → correction_g
```

not directly:

```text
features → real_mass_g
```

---

## 1. Dataset Row Definition

Each row should represent **one segmented object instance**.

```text
one image with 3 detected objects → 3 dataset rows
```

Each row should contain:

- object identity and traceability columns;
- semantic/category information;
- geometry features from segmentation;
- depth/thickness features if available;
- volume and physics baseline features;
- label-quality information;
- target columns for training and evaluation.

---

## 2. Main Target Definition

| Column | Type | Used as Model Input? | Description |
|---|---:|---:|---|
| `real_mass_g` | float | No | The measured or pseudo-estimated object mass in grams. This is the real ground-truth label only when `mass_label_type = measured`. |
| `mass_base_g` | float | Yes | Physics baseline mass computed from estimated volume and effective density. |
| `correction_g` | float | Target | The residual correction the model should learn. Computed as `real_mass_g - mass_base_g`. |
| `predicted_correction_g` | float | No | Output produced by the trained model. |
| `mass_pred_g` | float | No | Final predicted mass after inference. Computed as `mass_base_g + predicted_correction_g`. |

Main target:

```text
correction_g = real_mass_g - mass_base_g
```

Final prediction:

```text
mass_pred_g = mass_base_g + predicted_correction_g
```

---

## 3. Recommended Model Inputs

### 3.1 Semantic and Material Features

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `class` | categorical | Yes | Waste class, e.g. `plastic_bottle`, `metal_can`, `paper_cardboard`, `glass`, `organic_waste`. |
| `class_id` | integer | Optional | Numeric class identifier. Useful for models that do not directly handle text categories. |
| `material` | categorical | Recommended | Material group, e.g. `PET`, `plastic_film`, `aluminum`, `glass`, `cardboard`, `organic`. |
| `material_id` | integer | Optional | Numeric material identifier. Useful for MLP/sklearn pipelines. |
| `hollow_prior` | float | Recommended | Prior indicating whether the object is usually hollow. Example: bottle/can ≈ `1.0`, cardboard ≈ `0.2`. |
| `effective_density_g_cm3` | float | Yes | Effective density prior for the object class/material. This should represent practical waste density, not necessarily solid material density. |

Why these matter:

```text
same volume + different material = different mass
same class + different hollow behavior = different mass correction
```

---

### 3.2 2D Geometry Features from Segmentation

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `mask_area_px` | float | Yes | Number of pixels belonging to the segmented object mask. |
| `mask_area_cm2` | float | Yes | Projected object area in square centimeters. Computed from `mask_area_px` and calibration ratio. |
| `bbox_width_px` | float | Recommended | Width of the object bounding box in pixels. |
| `bbox_height_px` | float | Recommended | Height of the object bounding box in pixels. |
| `bbox_width_cm` | float | Recommended | Bounding-box width converted to centimeters. |
| `bbox_height_cm` | float | Recommended | Bounding-box height converted to centimeters. |
| `bbox_area_px` | float | Recommended | Bounding-box area in pixels. |
| `bbox_area_cm2` | float | Recommended | Bounding-box area in square centimeters. |
| `aspect_ratio` | float | Recommended | Object width divided by height. Helps distinguish elongated objects from compact ones. |
| `perimeter_px` | float | Recommended | Length of the object mask contour in pixels. Useful for compactness and irregularity. |
| `perimeter_cm` | float | Optional | Contour perimeter converted to centimeters using calibration ratio. |

Typical formulas:

```text
bbox_area_px = bbox_width_px × bbox_height_px
bbox_area_cm2 = bbox_width_cm × bbox_height_cm
aspect_ratio = bbox_width_cm / bbox_height_cm
```

If using calibration ratio:

```text
bbox_width_cm = bbox_width_px × cm_per_pixel_x
bbox_height_cm = bbox_height_px × cm_per_pixel_y
mask_area_cm2 = mask_area_px × cm_per_pixel_x × cm_per_pixel_y
```

---

### 3.3 Shape Irregularity Features

These features help represent object state indirectly when no manual state labels exist.

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `convex_hull_area_px` | float | Recommended | Area of the convex hull around the object mask. Similar to a rubber band wrapping around the object. |
| `convex_hull_area_cm2` | float | Optional | Convex hull area converted to square centimeters. |
| `solidity` | float | Recommended | Measures how compact/filled the mask is. Computed as `mask_area_px / convex_hull_area_px`. |
| `extent` | float | Recommended | Measures how much of the bounding box is occupied by the mask. Computed as `mask_area_px / bbox_area_px`. |
| `compactness` | float | Recommended | Measures boundary irregularity. Computed as `perimeter_px² / mask_area_px`. |
| `circularity` | float | Optional | Alternative compactness-like feature. Computed as `4π × mask_area_px / perimeter_px²`. |

Useful formulas:

```text
solidity = mask_area_px / convex_hull_area_px
extent = mask_area_px / bbox_area_px
compactness = perimeter_px² / mask_area_px
circularity = 4π × mask_area_px / perimeter_px²
```

Interpretation:

| Feature Pattern | Possible Meaning |
|---|---|
| high solidity | compact or regular object |
| low solidity | folded, irregular, concave, or fragmented object |
| high compactness | irregular boundary, wrinkles, deformation |
| high extent | object fills most of its bounding box |
| low extent | thin, irregular, or sparse object shape |

---

### 3.4 Depth Features

These features are extracted from the depth map inside the segmentation mask.

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `depth_mean` | float | Recommended if depth exists | Mean predicted depth inside the object mask. |
| `depth_median` | float | Recommended if depth exists | Median predicted depth inside the object mask. More robust than mean. |
| `depth_std` | float | Recommended if depth exists | Standard deviation of depth inside the mask. Indicates depth variation. |
| `depth_min` | float | Optional | Minimum predicted depth inside the mask. |
| `depth_max` | float | Optional | Maximum predicted depth inside the mask. |
| `depth_range` | float | Recommended if depth exists | Difference between maximum and minimum depth. |
| `depth_p10` | float | Optional | 10th percentile of depth values inside the mask. |
| `depth_p90` | float | Optional | 90th percentile of depth values inside the mask. |
| `depth_iqr` | float | Optional | Interquartile depth range. Useful for robust variation measurement. |
| `depth_valid_ratio` | float | Recommended | Ratio of valid depth pixels inside the object mask. Used as a reliability feature. |
| `object_to_background_depth_ratio` | float | Recommended for pseudo-depth | Ratio between object depth and nearby background/table depth. Useful when depth is relative. |

Important note:

```text
Depth from monocular models is usually relative or scale-biased.
Do not treat it as metric centimeters unless calibrated.
```

---

### 3.5 Thickness / Height Features

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `estimated_thickness_cm` | float | Recommended | Estimated object height/thickness in centimeters. Used to estimate volume. |
| `thickness_source` | categorical | Recommended | Source of the thickness estimate: `calibrated_depth`, `manual`, `class_prior`, `pseudo_depth`, `unknown`. |
| `table_depth_cm` | float | Optional | Calibrated camera-to-table distance in centimeters. |
| `object_depth_cm` | float | Optional | Estimated object surface depth in centimeters. |
| `thickness_prior_cm` | float | Optional | Class/material prior thickness used when depth is missing or unreliable. |

Possible formula for controlled setup:

```text
estimated_thickness_cm = table_depth_cm - object_depth_cm
```

When using pseudo or guessed thickness, mark the row using:

```text
thickness_source = pseudo_depth
```

or:

```text
thickness_source = class_prior
```

---

### 3.6 Volume Features

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `volume_box_cm3` | float | Optional | Coarse volume using the bounding box area and thickness. |
| `volume_mask_cm3` | float | Recommended | Volume proxy using mask projected area and thickness. |
| `volume_depth_cm3` | float | Optional | Depth-integrated volume estimate, if calibrated depth and background plane are available. |
| `selected_volume_cm3` | float | Yes | The volume value selected for computing the physics baseline. |
| `volume_source` | categorical | Recommended | Source of selected volume: `mask_thickness`, `bbox_thickness`, `depth_integral`, `class_prior`, `pseudo`. |

Typical formulas:

```text
volume_box_cm3 = bbox_width_cm × bbox_height_cm × estimated_thickness_cm
volume_mask_cm3 = mask_area_cm2 × estimated_thickness_cm
mass_base_g = selected_volume_cm3 × effective_density_g_cm3
```

If depth integration is implemented:

```text
volume_depth_cm3 = Σ(pixel_area_cm2 × height_pixel_cm)
```

---

### 3.7 Physics Baseline Features

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `selected_volume_cm3` | float | Yes | Volume estimate used for the physics baseline. |
| `effective_density_g_cm3` | float | Yes | Effective density prior used for the object class/material. |
| `mass_base_g` | float | Yes | Physics baseline mass estimate. Computed as `selected_volume_cm3 × effective_density_g_cm3`. |
| `baseline_method` | categorical | Recommended | Method used to compute `mass_base_g`, e.g. `volume_density`, `pseudo_volume_density`, `class_prior_density`. |

The mass model should receive `mass_base_g` as an input feature because it learns how much to correct the physics baseline.

---

### 3.8 Reliability and Data-Quality Features

| Feature | Type | Required? | Description |
|---|---:|---:|---|
| `detection_confidence` | float | Optional | Detection confidence from YOLO or other detector. |
| `mask_confidence` | float | Optional | Segmentation confidence if available. |
| `depth_valid_ratio` | float | Recommended if depth exists | Ratio of valid depth pixels inside the mask. |
| `dimension_source` | categorical | Recommended | Source of metric dimensions: `calibrated`, `aruco`, `homography`, `manual`, `guessed`, `pseudo`. |
| `mass_label_type` | categorical | Yes | Label quality type: `measured`, `estimated_from_reference`, `pseudo_formula`, `unknown`. |
| `label_confidence` | float | Recommended | Confidence score for the mass label. Example: measured = `1.0`, estimated = `0.3–0.5`, pseudo = `0.1–0.2`. |
| `sample_weight` | float | Recommended | Weight used during training. Measured samples should have higher weight than pseudo-labeled samples. |

Recommended sample weights:

| Mass Label Type | Recommended Weight | Use in Training? | Use in Validation/Test? |
|---|---:|---:|---:|
| `measured` | `1.0` | Yes | Yes |
| `estimated_from_reference` | `0.3–0.5` | Optional | No |
| `pseudo_formula` | `0.1–0.2` | Optional | No |
| `unknown` | `0.0` | No | No |

---

## 4. Columns for Traceability Only

These columns should be saved in the dataset but not used as model inputs.

| Column | Type | Used as Model Input? | Description |
|---|---:|---:|---|
| `object_id` | string | No | Unique physical object identifier. Used for group splitting and avoiding leakage. |
| `image_id` | string | No | Unique image identifier. |
| `source_dataset` | string | No | Dataset source, e.g. `real_measured`, `taco`, `realwaste`, `aquatrash`, `pseudo_auxiliary`. |
| `image_path` | string | No | Path to source image. |
| `mask_path` | string | No | Path to segmentation mask. |
| `depth_path` | string | No | Path to depth map, if available. |
| `split` | string | No | Train/validation/test split assignment. |
| `calibration_id` | string | No | ID of calibration profile used. |
| `feature_version` | string | No | Version of feature extraction logic. |

---

## 5. Columns That Must Not Be Used as Model Inputs

| Column | Reason |
|---|---|
| `real_mass_g` | This is the label. Using it as input causes target leakage. |
| `correction_g` | This is the target. |
| `predicted_correction_g` | This is produced by the model after inference. |
| `mass_pred_g` | This is produced after inference. |
| `abs_baseline_error_g` | Derived from true mass; leakage. |
| `baseline_relative_error` | Derived from true mass; leakage. |
| `object_id` | Identifier leakage. |
| `image_id` | Identifier leakage. |
| `image_path` | Filename/path leakage. |
| `mask_path` | Filename/path leakage. |
| `depth_path` | Filename/path leakage. |
| `split` | Split leakage. |
| `source_dataset` | Can cause domain shortcut if used carelessly. Prefer use for analysis/filtering, not model input. |

---

## 6. Minimum Recommended Feature Set

For the first working version, use this compact set.

| Feature | Type | Description |
|---|---:|---|
| `class` | categorical | Waste category. |
| `material` | categorical | Material group. |
| `hollow_prior` | float | Prior for hollow/container-like behavior. |
| `effective_density_g_cm3` | float | Effective density prior. |
| `mask_area_cm2` | float | Projected mask area. |
| `bbox_width_cm` | float | Projected bbox width. |
| `bbox_height_cm` | float | Projected bbox height. |
| `bbox_area_cm2` | float | Projected bbox area. |
| `aspect_ratio` | float | Width/height ratio. |
| `solidity` | float | Mask area divided by convex hull area. |
| `extent` | float | Mask area divided by bounding-box area. |
| `compactness` | float | Perimeter squared divided by mask area. |
| `depth_median` | float | Median depth inside object mask. |
| `depth_std` | float | Depth variability. |
| `depth_range` | float | Depth max-min range. |
| `depth_valid_ratio` | float | Reliability of depth. |
| `estimated_thickness_cm` | float | Estimated object height/thickness. |
| `selected_volume_cm3` | float | Volume used for baseline mass. |
| `mass_base_g` | float | Physics baseline mass. |

Target:

| Target | Formula |
|---|---|
| `correction_g` | `real_mass_g - mass_base_g` |

---

## 7. Example Dataset Schema

```csv
object_id,image_id,source_dataset,class,material,mass_label_type,sample_weight,mask_area_cm2,bbox_width_cm,bbox_height_cm,bbox_area_cm2,aspect_ratio,solidity,extent,compactness,depth_median,depth_std,depth_range,depth_valid_ratio,estimated_thickness_cm,thickness_source,selected_volume_cm3,volume_source,effective_density_g_cm3,hollow_prior,mass_base_g,real_mass_g,correction_g
obj_001,img_001,real_measured,plastic_bottle,PET,measured,1.0,132.4,6.2,21.5,133.3,0.28,0.84,0.71,15.2,0.72,0.06,0.18,0.95,4.8,calibrated_depth,635.5,mask_thickness,0.045,1.0,28.6,24.5,-4.1
obj_002,img_002,pseudo_auxiliary,metal_can,aluminum,pseudo_formula,0.2,91.8,6.4,9.4,60.2,0.68,0.93,0.79,11.7,0.54,0.05,0.11,0.88,4.1,pseudo_depth,376.4,pseudo,0.075,1.0,28.2,25.0,-3.2
```

---

## 8. Training and Evaluation Split Recommendation

Because the dataset may contain measured and pseudo-labeled samples, use this strategy:

```text
train = measured_train + optional pseudo_train
validation = measured_val only
test = measured_test only
```

Important rules:

1. Use measured samples for final validation and test.
2. Use pseudo-labeled samples only in training.
3. Use lower sample weights for pseudo-labeled samples.
4. Use `object_id` for group-aware splitting.
5. Do not let the same physical object appear in both train and test.

---

## 9. Recommended Model Input Construction

### For CatBoost

CatBoost can handle categorical features directly.

```text
X = [
  class,
  material,
  hollow_prior,
  effective_density_g_cm3,
  mask_area_cm2,
  bbox_width_cm,
  bbox_height_cm,
  bbox_area_cm2,
  aspect_ratio,
  solidity,
  extent,
  compactness,
  depth_median,
  depth_std,
  depth_range,
  depth_valid_ratio,
  estimated_thickness_cm,
  selected_volume_cm3,
  mass_base_g
]

y = correction_g
sample_weight = sample_weight
categorical_features = [class, material]
```

### For LightGBM / XGBoost / sklearn

Encode categorical columns first.

```text
categorical columns:
  class
  material

numeric columns:
  hollow_prior
  effective_density_g_cm3
  mask_area_cm2
  bbox_width_cm
  bbox_height_cm
  bbox_area_cm2
  aspect_ratio
  solidity
  extent
  compactness
  depth_median
  depth_std
  depth_range
  depth_valid_ratio
  estimated_thickness_cm
  selected_volume_cm3
  mass_base_g

target:
  correction_g
```

---

## 10. Evaluation Outputs

After the model predicts `predicted_correction_g`, compute:

```text
mass_pred_g = mass_base_g + predicted_correction_g
baseline_error_g = real_mass_g - mass_base_g
model_error_g = real_mass_g - mass_pred_g
```

Recommended metrics:

| Metric | Meaning |
|---|---|
| `MAE_g` | Average absolute mass error in grams. Best primary metric. |
| `RMSE_g` | Penalizes large errors. |
| `MedianAE_g` | Robust typical error. |
| `R2` | Explained variance. Use carefully with small datasets. |
| `sMAPE` | Relative error with safer behavior than MAPE for small masses. |
| `per_class_MAE_g` | Important because classes have different mass ranges. |
| `baseline_vs_model_improvement_%` | Shows whether the learned correction improves the physics baseline. |

---

## 11. Short Thesis Explanation

The mass-estimation dataset is represented as an object-level tabular dataset. Each segmented object is converted into semantic, geometric, depth, volume, and reliability features. A physics-based baseline mass is first computed from the estimated object volume and class-specific effective density. The learning model is then trained to predict the residual correction between the measured mass and this baseline. This design keeps the model interpretable, reduces the burden on the regressor, and allows direct comparison between a physics-only estimate and a learned hybrid estimate.
