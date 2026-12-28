import gleeunit/should
import utils/list_paging

pub fn refresh_limit_test() {
  list_paging.refresh_limit(0) |> should.equal(100)
  list_paging.refresh_limit(250) |> should.equal(250)
  list_paging.refresh_limit(2500) |> should.equal(1000)
}

pub fn probe_limit_test() {
  list_paging.probe_limit(100) |> should.equal(101)
  list_paging.probe_limit(list_paging.max_page) |> should.equal(1000)
}

pub fn split_probe_test() {
  list_paging.split_probe([1, 2, 3], 2)
  |> should.equal(#([1, 2], True))
  list_paging.split_probe([1, 2], 2)
  |> should.equal(#([1, 2], False))
}

pub fn append_new_test() {
  list_paging.append_new([1, 2], [2, 3, 1, 4], fn(x) { x })
  |> should.equal([1, 2, 3, 4])
}
