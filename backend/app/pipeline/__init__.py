"""Media and visual intelligence processing pipeline (Phase 4).

Implemented:
- frame_extractor.py     (Sequential OpenCV extraction, timestamp provenance, blur/dedup filter)
- aligner.py             (Timestamp alignment with transcript segments & sensory tagging)
- gesture_estimator.py   (Gesture-to-Measurement Estimator using Bedrock Converse API)
- readiness_detector.py  (Cooking Readiness Detector for visual-only stage transitions)
- video_coordinator.py   (Worker-independent job coordinator with active-state guards & cleanup)
"""
