from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import DateField, HiddenField, StringField, SubmitField, TextAreaField
from wtforms.validators import DataRequired, Length, Optional, Regexp


class InventoryReceiptForm(FlaskForm):
    item_id = HiddenField("Item", validators=[DataRequired(message="Item Code is required.")])
    batch = StringField("Batch", validators=[DataRequired(), Length(max=128)])
    received_qty = StringField(
        "Received Quantity",
        validators=[
            DataRequired(message="Received Quantity is required."),
            Regexp(r"^[0-9]+$", message="Received Quantity must be a whole number."),
            Length(max=19),
        ],
    )
    mfg_date = DateField("MFG Date", validators=[DataRequired()])
    exp_date = DateField("EXP Date", validators=[DataRequired()])
    submit = SubmitField("Save Inventory Receipt")


class InventoryUploadForm(FlaskForm):
    file = FileField("Excel file", validators=[FileRequired(), FileAllowed(["xlsx"], "Upload an .xlsx file.")])
    submit = SubmitField("Validate Excel")


class DirectReceiptForm(FlaskForm):
    item_id = HiddenField("Item", validators=[DataRequired(message="Item Code is required.")])
    received_qty = StringField("Received Quantity", validators=[DataRequired(message="Received Quantity is required."), Regexp(r"^[0-9]+$", message="Received Quantity must be a whole number."), Length(max=19)])
    good_qty = StringField("Good Quantity", validators=[DataRequired(message="Good Quantity is required."), Regexp(r"^[0-9]+$", message="Good Quantity must be a whole number."), Length(max=19)])
    damage_qty = StringField("Damage Quantity", default="0", validators=[Optional(), Regexp(r"^[0-9]+$", message="Damage Quantity must be a whole number."), Length(max=19)])
    missing_qty = StringField("Missing Quantity", default="0", validators=[Optional(), Regexp(r"^[0-9]+$", message="Missing Quantity must be a whole number."), Length(max=19)])
    damage_remarks = TextAreaField("Damage Reason", validators=[Length(max=2000)])
    submit = SubmitField("Confirm Direct Receipt")


class DirectAllocationForm(FlaskForm):
    submit = SubmitField("Confirm Allocation")
