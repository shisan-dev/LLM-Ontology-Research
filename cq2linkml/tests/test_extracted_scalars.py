"""LLM JSON numeric/boolean literals must survive the string-valued storage model."""
import pytest
from pydantic import ValidationError
from cq2linkml.schema import ExtractedAttribute


@pytest.mark.parametrize(('value','expected'), [(2,'2'),(2.5,'2.5'),(True,'true'),(False,'false'),('运行态','运行态')])
def test_extracted_scalar_is_preserved(value, expected):
    assert ExtractedAttribute(attr_name='timeSlice', value=value).value == expected


@pytest.mark.parametrize('value', [[],{},float('nan'),float('inf')])
def test_structured_or_nonfinite_values_are_not_silently_stringified(value):
    with pytest.raises(ValidationError):
        ExtractedAttribute(attr_name='timeSlice', value=value)
