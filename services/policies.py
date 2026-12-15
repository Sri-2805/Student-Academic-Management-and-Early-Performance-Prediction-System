from copy import deepcopy

from models.academic_setting import AcademicSetting


DEFAULT_SETTINGS = {
    "performance_thresholds": {
        "excellent_min": 85,
        "good_min": 70,
        "average_min": 50
    },
    "academic_risk_thresholds": {
        "at_risk_below": 50,
        "needs_attention_below": 65
    },
    "attendance_policy": {
        "minimum_percent": 75,
        "categories": {
            "excellent_min": 90,
            "good_min": 85,
            "eligible_min": 75,
            "critical_min": 65
        },
        "allow_exemptions": True,
        "allow_condonation": True
    },
    "prediction_checkpoints": [25, 50, 75]
}


def get_policies():
    policies = deepcopy(DEFAULT_SETTINGS)
    for setting in AcademicSetting.query.filter(
        AcademicSetting.key.in_(DEFAULT_SETTINGS.keys())
    ).all():
        policies[setting.key] = setting.value
    return policies


def classify_performance(percentage, thresholds):
    if percentage >= thresholds["excellent_min"]:
        return "Excellent"
    if percentage >= thresholds["good_min"]:
        return "Good"
    if percentage >= thresholds["average_min"]:
        return "Average"
    return "At Risk"


def classify_academic_risk(percentage, failed_subjects, thresholds):
    if failed_subjects > 0 or percentage < thresholds["at_risk_below"]:
        return "At Risk"
    if percentage < thresholds["needs_attention_below"]:
        return "Needs Attention"
    return "On Track"


def classify_attendance(percentage, policy):
    categories = policy["categories"]
    if percentage >= categories["excellent_min"]:
        return "Excellent"
    if percentage >= categories["good_min"]:
        return "Good"
    if percentage >= policy["minimum_percent"]:
        return "Eligible"
    if percentage >= categories["critical_min"]:
        return "Critical"
    return "Severe"
