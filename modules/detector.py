import cv2
import numpy as np
import ncnn
import logging
from typing import Optional, List, Tuple

log = logging.getLogger(__name__)


class Detection:
    def __init__(self, bbox, mask, conf, cut_point):
        self.bbox = bbox
        self.mask = mask
        self.conf = conf
        self.cut_point = cut_point


class FishHeadDetector:
    def __init__(self, model_path: str, conf: float = 0.55,
                 imgsz: int = 640, num_threads: int = 4):
        self.conf_threshold = conf
        self.imgsz = imgsz
        self.net = ncnn.Net()
        self.net.opt.use_vulkan_compute = False
        self.net.opt.num_threads = num_threads
        self.net.load_param(f"{model_path}/model.ncnn.param")
        self.net.load_model(f"{model_path}/model.ncnn.bin")
        log.info(f"NCNN model loaded from {model_path}")

    def _letterbox(self, img, new_shape=640):
        shape = img.shape[:2]
        r = min(new_shape / shape[0], new_shape / shape[1])
        new_unpad = (int(round(shape[1] * r)), int(round(shape[0] * r)))
        dw = (new_shape - new_unpad[0]) / 2
        dh = (new_shape - new_unpad[1]) / 2
        img_resized = cv2.resize(img, new_unpad, interpolation=cv2.INTER_LINEAR)
        top    = int(round(dh - 0.1))
        bottom = int(round(dh + 0.1))
        left   = int(round(dw - 0.1))
        right  = int(round(dw + 0.1))
        img_padded = cv2.copyMakeBorder(
            img_resized, top, bottom, left, right,
            cv2.BORDER_CONSTANT, value=(114, 114, 114))
        return img_padded, r, (left, top)

    def _sigmoid(self, x):
        return 1.0 / (1.0 + np.exp(-x))

    def _nms(self, boxes, scores, iou_threshold=0.45):
        if len(boxes) == 0:
            return []
        idxs = cv2.dnn.NMSBoxes(
            boxes.tolist(), scores.tolist(),
            self.conf_threshold, iou_threshold)
        if len(idxs) == 0:
            return []
        return idxs.flatten().tolist() if hasattr(idxs, 'flatten') else list(idxs)

    def detect(self, img: np.ndarray) -> List[Detection]:
        orig_h, orig_w = img.shape[:2]
        img_pre, scale, (pad_x, pad_y) = self._letterbox(img, self.imgsz)

        mat_in = ncnn.Mat.from_pixels(
            img_pre, ncnn.Mat.PixelType.PIXEL_BGR2RGB, self.imgsz, self.imgsz)
        mat_in.substract_mean_normalize(
            [0.0, 0.0, 0.0], [1/255.0, 1/255.0, 1/255.0])

        ex = self.net.create_extractor()
        ex.input("in0", mat_in)
        _, out0 = ex.extract("out0")
        _, out1 = ex.extract("out1")

        preds  = np.array(out0)
        protos = np.array(out1)

        scores = preds[4]
        keep   = scores > self.conf_threshold
        if not np.any(keep):
            return []

        preds  = preds[:, keep]
        boxes_xywh  = preds[:4].T
        confs       = preds[4]
        mask_coefs  = preds[5:].T

        boxes_xyxy = np.zeros_like(boxes_xywh)
        boxes_xyxy[:, 0] = boxes_xywh[:, 0] - boxes_xywh[:, 2] / 2
        boxes_xyxy[:, 1] = boxes_xywh[:, 1] - boxes_xywh[:, 3] / 2
        boxes_xyxy[:, 2] = boxes_xywh[:, 0] + boxes_xywh[:, 2] / 2
        boxes_xyxy[:, 3] = boxes_xywh[:, 1] + boxes_xywh[:, 3] / 2

        boxes_nms = boxes_xywh.copy()
        boxes_nms[:, 0] -= boxes_nms[:, 2] / 2
        boxes_nms[:, 1] -= boxes_nms[:, 3] / 2
        keep_idxs = self._nms(boxes_nms, confs)
        if not keep_idxs:
            return []

        boxes_xyxy = boxes_xyxy[keep_idxs]
        confs      = confs[keep_idxs]
        mask_coefs = mask_coefs[keep_idxs]

        proto_h, proto_w = protos.shape[1], protos.shape[2]
        protos_flat = protos.reshape(32, -1)
        masks = self._sigmoid(mask_coefs @ protos_flat).reshape(-1, proto_h, proto_w)

        detections = []
        for i in range(len(keep_idxs)):
            mask = cv2.resize(masks[i], (self.imgsz, self.imgsz))
            py2 = self.imgsz - pad_y if pad_y > 0 else self.imgsz
            px2 = self.imgsz - pad_x if pad_x > 0 else self.imgsz
            mask = mask[pad_y:py2, pad_x:px2]
            if mask.shape[0] == 0 or mask.shape[1] == 0:
                continue
            mask = cv2.resize(mask, (orig_w, orig_h))
            mask_bin = (mask > 0.5).astype(np.uint8)

            x1 = max(0, min(orig_w-1, (boxes_xyxy[i][0] - pad_x) / scale))
            y1 = max(0, min(orig_h-1, (boxes_xyxy[i][1] - pad_y) / scale))
            x2 = max(0, min(orig_w-1, (boxes_xyxy[i][2] - pad_x) / scale))
            y2 = max(0, min(orig_h-1, (boxes_xyxy[i][3] - pad_y) / scale))

            mask_clean = np.zeros_like(mask_bin)
            mask_clean[int(y1):int(y2), int(x1):int(x2)] = \
                mask_bin[int(y1):int(y2), int(x1):int(x2)]

            ys, xs = np.where(mask_clean > 0)
            if len(xs) == 0:
                continue
            x_max = xs.max()
            y_center = int(np.median(ys[xs >= (x_max - 5)]))
            cut_point = (int(x_max), y_center)

            detections.append(Detection(
                bbox=(float(x1), float(y1), float(x2), float(y2)),
                mask=mask_clean,
                conf=float(confs[i]),
                cut_point=cut_point
            ))
        return detections

    def draw(self, img: np.ndarray, detections: List[Detection]) -> np.ndarray:
        overlay = img.copy()
        for det in detections:
            color_mask = np.zeros_like(img)
            color_mask[det.mask > 0] = (80, 200, 255)
            overlay = cv2.addWeighted(overlay, 1.0, color_mask, 0.4, 0)
            x1, y1, x2, y2 = map(int, det.bbox)
            cv2.rectangle(overlay, (x1, y1), (x2, y2), (80, 200, 255), 2)
            cv2.putText(overlay, f"head {det.conf:.2f}",
                        (x1, y1 - 8), cv2.FONT_HERSHEY_SIMPLEX,
                        0.6, (80, 200, 255), 2)
            cx, cy = det.cut_point
            cv2.drawMarker(overlay, (cx, cy), (0, 0, 255),
                           cv2.MARKER_CROSS, 30, 3)
            cv2.putText(overlay, "CUT", (cx + 10, cy - 10),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 0, 255), 2)
        return overlay
