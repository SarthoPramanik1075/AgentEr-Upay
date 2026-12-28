"""baseline schema: every table as of the end of Phase 2 (databases created before migrations are stamped here)

Revision ID: 0001
Revises: 
Create Date: 2026-12-28 23:32:25.143606
"""
from alembic import op
import sqlalchemy as sa


revision = '0001'
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('adaptive_changes',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('created_date', sa.String(length=10), nullable=False),
    sa.Column('params', sa.Text(), nullable=False),
    sa.Column('reasons', sa.Text(), nullable=False),
    sa.Column('profile', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('mode', sa.String(length=8), nullable=False),
    sa.Column('decided_by', sa.String(length=32), nullable=True),
    sa.Column('decided_at', sa.String(length=32), nullable=True),
    sa.Column('created_at', sa.String(length=32), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_index('ix_adaptive_agent', 'adaptive_changes', ['agent_id', 'status'], unique=False)
    op.create_table('agents',
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('division', sa.String(length=32), nullable=False),
    sa.Column('location_type', sa.String(length=32), nullable=False),
    sa.Column('urban', sa.Integer(), nullable=False),
    sa.Column('garment', sa.Integer(), nullable=False),
    sa.Column('remittance', sa.Integer(), nullable=False),
    sa.Column('agri', sa.Integer(), nullable=False),
    sa.Column('university', sa.Integer(), nullable=False),
    sa.Column('capacity_cash', sa.Float(), nullable=False),
    sa.Column('capacity_efloat', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('agent_id')
    )
    op.create_table('alerts',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('date', sa.String(length=10), nullable=False),
    sa.Column('type', sa.String(length=24), nullable=False),
    sa.Column('severity', sa.String(length=8), nullable=False),
    sa.Column('message', sa.String(length=300), nullable=False),
    sa.Column('params', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=8), nullable=False),
    sa.Column('created_at', sa.String(length=32), nullable=False),
    sa.Column('acked_by', sa.String(length=32), nullable=True),
    sa.Column('acked_at', sa.String(length=32), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('agent_id', 'date', 'type')
    )
    op.create_table('audit_log',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('ts', sa.String(length=32), nullable=False),
    sa.Column('actor', sa.String(length=32), nullable=False),
    sa.Column('action', sa.String(length=32), nullable=False),
    sa.Column('entity', sa.String(length=24), nullable=False),
    sa.Column('entity_id', sa.String(length=32), nullable=True),
    sa.Column('detail', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('config',
    sa.Column('key', sa.String(length=48), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.PrimaryKeyConstraint('key')
    )
    op.create_table('daily',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('date', sa.String(length=10), nullable=False),
    sa.Column('observed_cashout', sa.Float(), nullable=False),
    sa.Column('observed_cashin', sa.Float(), nullable=False),
    sa.Column('opening_cash', sa.Float(), nullable=False),
    sa.Column('closing_cash', sa.Float(), nullable=False),
    sa.Column('opening_efloat', sa.Float(), nullable=False),
    sa.Column('closing_efloat', sa.Float(), nullable=False),
    sa.Column('cash_topup', sa.Float(), nullable=False),
    sa.Column('efloat_topup', sa.Float(), nullable=False),
    sa.Column('cash_stockout', sa.Integer(), nullable=False),
    sa.Column('efloat_stockout', sa.Integer(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('agent_id', 'date')
    )
    op.create_index('ix_daily_agent_date', 'daily', ['agent_id', 'date'], unique=False)
    op.create_table('detected_events',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('scope', sa.String(length=12), nullable=False),
    sa.Column('target', sa.String(length=32), nullable=False),
    sa.Column('flow', sa.String(length=8), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('direction', sa.String(length=5), nullable=False),
    sa.Column('multiplier', sa.Float(), nullable=False),
    sa.Column('start_date', sa.String(length=10), nullable=False),
    sa.Column('end_date', sa.String(length=10), nullable=False),
    sa.Column('evidence', sa.Text(), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('event_id', sa.Integer(), nullable=True),
    sa.Column('created_date', sa.String(length=10), nullable=False),
    sa.Column('decided_by', sa.String(length=32), nullable=True),
    sa.Column('decided_at', sa.String(length=32), nullable=True),
    sa.Column('created_at', sa.String(length=32), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('events',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('scope', sa.String(length=12), nullable=False),
    sa.Column('target', sa.String(length=32), nullable=True),
    sa.Column('kind', sa.String(length=16), nullable=False),
    sa.Column('flow', sa.String(length=8), nullable=False),
    sa.Column('multiplier', sa.Float(), nullable=False),
    sa.Column('start_date', sa.String(length=10), nullable=False),
    sa.Column('end_date', sa.String(length=10), nullable=False),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.Column('active', sa.Boolean(), nullable=False),
    sa.Column('created_by', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.String(length=32), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('ground_truth',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('date', sa.String(length=10), nullable=False),
    sa.Column('true_cashout_demand', sa.Float(), nullable=False),
    sa.Column('true_cashin_demand', sa.Float(), nullable=False),
    sa.Column('unserved_cashout', sa.Float(), nullable=False),
    sa.Column('unserved_cashin', sa.Float(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('agent_id', 'date')
    )
    op.create_table('orders',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('plan_date', sa.String(length=10), nullable=False),
    sa.Column('due_date', sa.String(length=10), nullable=False),
    sa.Column('kind', sa.String(length=8), nullable=False),
    sa.Column('amount', sa.Float(), nullable=False),
    sa.Column('order_type', sa.String(length=10), nullable=False),
    sa.Column('status', sa.String(length=12), nullable=False),
    sa.Column('scheduled_for', sa.String(length=10), nullable=True),
    sa.Column('note', sa.String(length=200), nullable=True),
    sa.Column('created_by', sa.String(length=32), nullable=False),
    sa.Column('created_at', sa.String(length=32), nullable=False),
    sa.Column('updated_at', sa.String(length=32), nullable=False),
    sa.PrimaryKeyConstraint('id')
    )
    op.create_table('reports',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=False),
    sa.Column('date', sa.String(length=10), nullable=False),
    sa.Column('reported_cash', sa.Float(), nullable=True),
    sa.Column('ledger_cash', sa.Float(), nullable=False),
    sa.Column('gap', sa.Float(), nullable=True),
    sa.Column('gap_pct', sa.Float(), nullable=True),
    sa.Column('status', sa.String(length=24), nullable=False),
    sa.Column('source', sa.String(length=12), nullable=False),
    sa.Column('submitted_at', sa.String(length=32), nullable=True),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('agent_id', 'date')
    )
    op.create_table('users',
    sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
    sa.Column('username', sa.String(length=32), nullable=False),
    sa.Column('password_hash', sa.String(length=80), nullable=False),
    sa.Column('role', sa.String(length=8), nullable=False),
    sa.Column('agent_id', sa.String(length=8), nullable=True),
    sa.Column('display_name', sa.String(length=40), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('username')
    )


def downgrade() -> None:
    op.drop_table('users')
    op.drop_table('reports')
    op.drop_table('orders')
    op.drop_table('ground_truth')
    op.drop_table('events')
    op.drop_table('detected_events')
    op.drop_index('ix_daily_agent_date', table_name='daily')
    op.drop_table('daily')
    op.drop_table('config')
    op.drop_table('audit_log')
    op.drop_table('alerts')
    op.drop_table('agents')
    op.drop_index('ix_adaptive_agent', table_name='adaptive_changes')
    op.drop_table('adaptive_changes')
