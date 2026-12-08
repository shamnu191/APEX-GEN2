from flask_wtf import FlaskForm
from flask_wtf.file import FileAllowed, FileField, FileRequired
from wtforms import HiddenField, StringField, SubmitField
from wtforms.validators import DataRequired, Length, Optional


class ItemForm(FlaskForm):
    item_code = StringField("Item Code", validators=[DataRequired(), Length(max=100)])
    item_name = StringField("Item Name", validators=[DataRequired(), Length(max=300)])
    uom_id = HiddenField("Unit of Measurement", validators=[DataRequired(), Length(max=32)])
    custom_unit_name = StringField("Custom Unit Name", validators=[Optional(), Length(max=120)])
    supplier_id = HiddenField("Supplier Name", validators=[DataRequired()])
    product_image = FileField("Product Image", validators=[FileAllowed(["jpg", "jpeg", "png", "webp"], "Product Image must be JPG, JPEG, PNG or WEBP.")])
    submit = SubmitField("Save Item")


class ItemUploadForm(FlaskForm):
    file = FileField("Excel file", validators=[FileRequired(), FileAllowed(["xlsx"], "Only .xlsx files are supported.")])
    edit_reason = StringField("Reason for Edit", validators=[Optional(), Length(max=1000)])
    submit = SubmitField("Validate & Preview")
