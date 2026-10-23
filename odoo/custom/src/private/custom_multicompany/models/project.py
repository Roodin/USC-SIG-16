# © 2026 Comunitea
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).
from odoo import fields, models


class ProjectProject(models.Model):
    _inherit = "project.project"

    company_id = fields.Many2one(
        default=lambda self: self.env.user.company_id.id,
    )