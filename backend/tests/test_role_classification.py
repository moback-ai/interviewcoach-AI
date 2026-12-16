from common.role_classification import (
    classify_job_description_is_technical,
    is_clear_non_coding_engineering,
)


ME_JD = """
Adaptive Innovations Corp. provides complete turn-key automated solutions specializing in custom automation,
robotics, tooling and testing equipment. Seeking a creative and driven mechanical engineer.
Design & develop mechanical system solutions. GD&T and drafting. Provide 3D modeling in SolidWorks.
Proficient in SolidWorks software and MS Office suite.
Pneumatics and vacuum system design. Bills of Material. Motor sizing.
"""


def test_mechanical_engineer_is_not_coding_role():
    assert classify_job_description_is_technical("Mechanical Engineer", ME_JD) is False
    assert is_clear_non_coding_engineering("Mechanical Engineer", ME_JD) is True


def test_software_engineer_is_coding_role():
    jd = "Build APIs in Python and React. Work with AWS, Docker, and Kubernetes."
    assert classify_job_description_is_technical("Software Engineer", jd) is True


def test_bare_engineer_title_without_coding_is_false():
    assert classify_job_description_is_technical("Engineer", "Join our growing team.") is False


def test_me_with_python_requirement_is_true():
    jd = ME_JD + "\nMust write Python scripts for test automation and data logging."
    assert classify_job_description_is_technical("Mechanical Engineer", jd) is True
