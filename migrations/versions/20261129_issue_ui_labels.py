"""Draft labels used by the W7 issue card UI."""
from alembic import op

revision = "20261129_issue_ui_labels"
down_revision = "20261129_issue_repeat_limit"
branch_labels = None
depends_on = None

LABELS = (
    ("show_less", "접기"), ("show_more", "더 보기"), ("basis", "근거"),
    ("date_missing", "선고일 정보 없음"),
    ("precedent_time_notice", "선고 당시 판단"),
    ("grade", "등급"), ("perspective_both", "양쪽 관점"),
    ("missing", "확인이 필요한 사항"), ("deadline", "기한·절차"),
    ("input_date", "입력된 날짜"), ("core", "핵심 쟁점"),
    ("folded", "관련 규정 안내"),
)


def upgrade():
    for code, label in LABELS:
        op.execute("INSERT INTO ui_labels(code,group_name,text_ko) VALUES "
                   f"('{code}','issue_card','{label}') ON CONFLICT (code) DO NOTHING")


def downgrade():
    quoted = ",".join(f"'{code}'" for code, _ in LABELS)
    op.execute(f"DELETE FROM ui_labels WHERE group_name='issue_card' AND code IN ({quoted})")
